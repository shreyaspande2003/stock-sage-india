"""Order-sheet vs realised-fills reconciliation and broker CSV import (§6.4, §6.9)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal

import pandas as pd

from stocksage.config import CapitalGainsTaxConfig
from stocksage.data.sqlite_store import SQLiteLedgerStore
from stocksage.portfolio.tax_lots import TaxLotLedger


@dataclass(frozen=True, slots=True)
class ReconciliationIssue:
    symbol: str
    issue_type: Literal["MISSING_FILL", "UNPLANNED_FILL", "QTY_MISMATCH", "SIDE_MISMATCH"]
    planned_side: str | None
    planned_qty: int
    filled_side: str | None
    filled_qty: int
    detail: str


@dataclass(frozen=True, slots=True)
class ReconciliationReport:
    sheet_date: date
    fill_date: date
    matched_count: int
    issues: tuple[ReconciliationIssue, ...]

    @property
    def clean(self) -> bool:
        return len(self.issues) == 0


def record_fill(
    store: SQLiteLedgerStore,
    *,
    fill_date: date,
    symbol: str,
    side: Literal["BUY", "SELL"],
    qty: int,
    price: float,
    charges: float,
    brokerage: float = 0.0,
    stt: float = 0.0,
    exchange_fee: float = 0.0,
    sebi_fee: float = 0.0,
    stamp_duty: float = 0.0,
    gst: float = 0.0,
    dp_charge: float = 0.0,
    source: str = "contract_note",
    fill_id: str | None = None,
) -> str:
    """Persist one executed fill idempotently into SQLite ``fills``."""
    fid = fill_id or hashlib.sha256(
        f"{fill_date.isoformat()}|{symbol}|{side}|{qty}|{price:.4f}|{charges:.2f}|{source}".encode()
    ).hexdigest()[:16]
    with store.connect() as con:
        con.execute(
            """
            INSERT OR REPLACE INTO fills (
                fill_id, date, symbol, side, qty, price, charges,
                brokerage, stt, exchange_fee, sebi_fee, stamp_duty, gst, dp_charge, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                fid,
                fill_date.isoformat(),
                symbol.strip().upper(),
                side,
                int(qty),
                float(price),
                float(charges),
                float(brokerage),
                float(stt),
                float(exchange_fee),
                float(sebi_fee),
                float(stamp_duty),
                float(gst),
                float(dp_charge),
                source,
            ),
        )
    return fid


def import_fills_csv(store: SQLiteLedgerStore, csv_path: str | Path) -> list[str]:
    """Import broker/manual fills CSV (`date,symbol,side,qty,price,charges[,stt,...]`) into SQLite."""
    df = pd.read_csv(csv_path)
    df.columns = [str(c).strip().lower() for c in df.columns]
    required = {"date", "symbol", "side", "qty", "price", "charges"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Fills CSV missing columns: {sorted(missing)}")

    imported: list[str] = []
    for r in df.itertuples(index=False):
        d = pd.to_datetime(r.date).date()
        side_str = str(r.side).strip().upper()
        if side_str not in ("BUY", "SELL"):
            raise ValueError(f"Invalid side in fills CSV: {r.side}")
        fid = record_fill(
            store,
            fill_date=d,
            symbol=str(r.symbol),
            side=side_str,  # type: ignore[arg-type]
            qty=int(r.qty),
            price=float(r.price),
            charges=float(r.charges),
            stt=float(getattr(r, "stt", 0.0) or 0.0),
            brokerage=float(getattr(r, "brokerage", 0.0) or 0.0),
            exchange_fee=float(getattr(r, "exchange_fee", 0.0) or 0.0),
            sebi_fee=float(getattr(r, "sebi_fee", 0.0) or 0.0),
            stamp_duty=float(getattr(r, "stamp_duty", 0.0) or 0.0),
            gst=float(getattr(r, "gst", 0.0) or 0.0),
            dp_charge=float(getattr(r, "dp_charge", 0.0) or 0.0),
            source=str(getattr(r, "source", "contract_note") or "contract_note"),
            fill_id=str(getattr(r, "fill_id", "") or "") or None,
        )
        imported.append(fid)
    return imported


def positions_from_fills(
    store: SQLiteLedgerStore,
    *,
    as_of_date: date | None = None,
    cg_cfg: CapitalGainsTaxConfig | None = None,
) -> tuple[dict[str, int], TaxLotLedger]:
    """Reconstruct actual holdings & FIFO tax lots strictly from SQLite ``fills`` (§6.4)."""
    ledger = TaxLotLedger(cg_cfg)
    with store.connect() as con:
        if as_of_date is not None:
            rows = con.execute(
                "SELECT * FROM fills WHERE date <= ? ORDER BY date ASC, CASE WHEN side='BUY' THEN 0 ELSE 1 END, fill_id ASC",
                (as_of_date.isoformat(),),
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM fills ORDER BY date ASC, CASE WHEN side='BUY' THEN 0 ELSE 1 END, fill_id ASC"
            ).fetchall()

    for r in rows:
        d = date.fromisoformat(str(r["date"]))
        sym = str(r["symbol"])
        side = str(r["side"])
        qty = int(r["qty"])
        px = float(r["price"])
        total_chg = float(r["charges"])
        stt = float(r["stt"])
        deductible = max(0.0, total_chg - stt)
        if side == "BUY":
            ledger.add_buy(
                symbol=sym,
                buy_date=d,
                qty=qty,
                price=px,
                deductible_charges=deductible,
                stt=stt,
                lot_id=str(r["fill_id"]),
            )
        else:
            ledger.sell_fifo(
                symbol=sym,
                sell_date=d,
                qty=qty,
                price=px,
                deductible_charges=deductible,
                stt=stt,
            )

    return ledger.open_positions(), ledger


def reconcile_sheet_vs_fills(
    store: SQLiteLedgerStore,
    *,
    sheet_date: date,
    fill_date: date,
) -> ReconciliationReport:
    """Compare planned ``order_sheet`` on ``sheet_date`` against executed ``fills`` on ``fill_date``."""
    with store.connect() as con:
        sheet_rows = con.execute(
            "SELECT symbol, side, qty FROM order_sheet WHERE date = ?",
            (sheet_date.isoformat(),),
        ).fetchall()
        fill_rows = con.execute(
            "SELECT symbol, side, SUM(qty) AS total_qty FROM fills WHERE date = ? GROUP BY symbol, side",
            (fill_date.isoformat(),),
        ).fetchall()

    planned = {str(r["symbol"]): (str(r["side"]), int(r["qty"])) for r in sheet_rows}
    actual = {str(r["symbol"]): (str(r["side"]), int(r["total_qty"])) for r in fill_rows}

    issues: list[ReconciliationIssue] = []
    matched = 0

    for sym in sorted(set(planned) | set(actual)):
        p = planned.get(sym)
        a = actual.get(sym)
        if p is not None and a is None:
            issues.append(
                ReconciliationIssue(sym, "MISSING_FILL", p[0], p[1], None, 0, f"Planned {p[0]} {p[1]} not filled")
            )
        elif p is None and a is not None:
            issues.append(
                ReconciliationIssue(sym, "UNPLANNED_FILL", None, 0, a[0], a[1], f"Unplanned {a[0]} {a[1]} (deviation)")
            )
        elif p is not None and a is not None:
            if p[0] != a[0]:
                issues.append(
                    ReconciliationIssue(sym, "SIDE_MISMATCH", p[0], p[1], a[0], a[1], f"Planned {p[0]} vs filled {a[0]}")
                )
            elif p[1] != a[1]:
                issues.append(
                    ReconciliationIssue(sym, "QTY_MISMATCH", p[0], p[1], a[0], a[1], f"Planned {p[1]} vs filled {a[1]}")
                )
            else:
                matched += 1

    return ReconciliationReport(
        sheet_date=sheet_date,
        fill_date=fill_date,
        matched_count=matched,
        issues=tuple(issues),
    )
