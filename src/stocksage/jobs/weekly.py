"""What-if rebalance preview and Sunday weekly health/drift report jobs (§6.3, §6.6)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd

from stocksage.config import load_config
from stocksage.data.lake import DuckDBLake
from stocksage.data.sqlite_store import SQLiteLedgerStore
from stocksage.jobs.nightly import NightlyRunResult, run_nightly_for_date
from stocksage.ledger.chain import verify_ledger_chain
from stocksage.ledger.reconcile import positions_from_fills
from stocksage.portfolio.construct import PlannedOrder
from stocksage.portfolio.tax_lots import TaxLot


def run_rebalance_preview(
    repo_root: str | Path,
    trade_date: date,
    *,
    initial_capital: float = 1_000_000.0,
) -> NightlyRunResult:
    """Force-simulate what orders would be generated if rebalanced on ``trade_date``."""
    return run_nightly_for_date(
        repo_root,
        trade_date,
        initial_capital=initial_capital,
        is_rebalance_override=True,
    )


def build_weekly_summary(repo_root: str | Path, as_of_date: date) -> dict[str, object]:
    """Compile weekly ledger-chain verification, data coverage, and 12-month LTCG countdown."""
    root = Path(repo_root).resolve()
    cfg = load_config(root)
    lake = DuckDBLake(root / cfg.base.paths.lake_dir)
    store = SQLiteLedgerStore(root / cfg.base.paths.sqlite_path)

    chain_res = verify_ledger_chain(
        store,
        jsonl_backup_path=root / cfg.base.paths.sqlite_path.parent / "ledger_chain.jsonl",
    )
    _, ledger = positions_from_fills(store, as_of_date=as_of_date, cg_cfg=cfg.tax.capital_gains)
    lots: list[TaxLot] = ledger.open_lots()
    lt_days = cfg.tax.capital_gains.ltcg_holding_days

    nearing_ltcg = [
        {
            "symbol": lot.symbol,
            "buy_date": lot.buy_date.isoformat(),
            "qty": lot.remaining,
            "days_to_ltcg": max(0, (lt_days + 1) - (as_of_date - lot.buy_date).days),
        }
        for lot in lots
    ]

    bars = lake.read_df("bars_raw")
    latest_bar_date = pd.to_datetime(bars["date"]).dt.date.max() if not bars.empty else None

    preview_res = run_rebalance_preview(root, as_of_date) if latest_bar_date == as_of_date else None
    preview_orders: list[PlannedOrder] = list(preview_res.orders) if preview_res else []

    return {
        "as_of_date": as_of_date.isoformat(),
        "chain_valid": chain_res.valid,
        "chain_length": chain_res.length,
        "latest_bar_date": latest_bar_date.isoformat() if latest_bar_date else None,
        "open_lots_tax_countdown": nearing_ltcg,
        "rebalance_preview_orders": len(preview_orders),
    }
