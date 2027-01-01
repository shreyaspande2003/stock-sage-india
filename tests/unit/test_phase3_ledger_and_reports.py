"""Unit tests for Phase 3 hash-chain tamper detection, reconciliation, drift, HTML, and Telegram."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from stocksage.data import SQLiteLedgerStore
from stocksage.ledger import (
    append_ledger_record,
    compute_cost_drift,
    compute_nav_drift,
    import_fills_csv,
    positions_from_fills,
    reconcile_sheet_vs_fills,
    verify_ledger_chain,
)
from stocksage.portfolio import PlannedOrder, TaxLot
from stocksage.quality import CheckResult, QualityReport
from stocksage.report import ReportContext, format_daily_telegram_summary, render_html_report
from stocksage.signals import RegimeSnapshot


def test_hash_chain_append_verify_and_tamper_detection(tmp_path: Path) -> None:
    store = SQLiteLedgerStore(tmp_path / "ledger.sqlite")
    jsonl_path = tmp_path / "ledger_chain.jsonl"

    e1 = append_ledger_record(
        store,
        run_id="r1",
        git_commit="aaa111",
        config_hash="c1",
        data_hash="d1",
        status="OK",
        payload={"trade_date": "2026-12-30", "orders": []},
        jsonl_backup_path=jsonl_path,
    )
    e2 = append_ledger_record(
        store,
        run_id="r2",
        git_commit="aaa111",
        config_hash="c1",
        data_hash="d2",
        status="OK",
        payload={"trade_date": "2026-12-31", "orders": [{"symbol": "TCS", "qty": 10}]},
        jsonl_backup_path=jsonl_path,
    )
    assert e2.prev_hash == e1.chain_hash
    ok = verify_ledger_chain(store, jsonl_backup_path=jsonl_path)
    assert ok.valid and ok.length == 2

    # Tampering SQLite row directly must break chain verification
    with store.connect() as con:
        con.execute("UPDATE ledger_chain SET payload_hash = 'deadbeef' WHERE seq = 1")
    broken = verify_ledger_chain(store, jsonl_backup_path=jsonl_path)
    assert not broken.valid
    assert "seq=1" in (broken.error or "")


def test_reconcile_import_and_drift_monitors(tmp_path: Path) -> None:
    store = SQLiteLedgerStore(tmp_path / "ledger.sqlite")
    sheet_d = date(2026, 12, 30)
    fill_d = date(2026, 12, 31)

    with store.connect() as con:
        con.execute(
            "INSERT INTO order_sheet (date, symbol, side, qty, order_type, limit_price, reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (sheet_d.isoformat(), "TCS", "BUY", 10, "limit_at_open", 4050.0, "REBALANCE_BUY"),
        )
        con.execute(
            "INSERT INTO order_sheet (date, symbol, side, qty, order_type, limit_price, reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (sheet_d.isoformat(), "INFY", "BUY", 20, "limit_at_open", 1800.0, "REBALANCE_BUY"),
        )

    csv_path = tmp_path / "contract_fills.csv"
    csv_path.write_text(
        "date,symbol,side,qty,price,charges,stt\n"
        "2026-12-31,TCS,BUY,10,4020.0,60.0,40.0\n"
        "2026-12-31,INFY,BUY,15,1790.0,40.0,27.0\n"
        "2026-12-31,SBIN,BUY,5,800.0,10.0,4.0\n",
        encoding="utf-8",
    )
    imported = import_fills_csv(store, csv_path)
    assert len(imported) == 3

    pos, _ = positions_from_fills(store)
    assert pos == {"TCS": 10, "INFY": 15, "SBIN": 5}

    rep = reconcile_sheet_vs_fills(store, sheet_date=sheet_d, fill_date=fill_d)
    assert not rep.clean
    assert rep.matched_count == 1
    issue_map = {i.symbol: i.issue_type for i in rep.issues}
    assert issue_map == {"INFY": "QTY_MISMATCH", "SBIN": "UNPLANNED_FILL"}

    real_df = pd.DataFrame([{"date": fill_d, "symbol": "TCS", "side": "BUY", "price": 4020.0, "charges": 60.0}])
    model_df = pd.DataFrame([{"date": fill_d, "symbol": "TCS", "side": "BUY", "price": 4010.0, "charges": 50.0}])
    cd = compute_cost_drift(realised_fills=real_df, modelled_fills=model_df, max_multiple=1.5)
    assert cd.cost_multiple == pytest.approx(1.2)
    assert cd.within_g3_limit

    nav_live = pd.DataFrame({"date": [sheet_d, fill_d], "nav": [1_000_000.0, 1_010_000.0]})
    nav_shad = pd.DataFrame({"date": [sheet_d, fill_d], "nav": [1_000_000.0, 1_011_000.0]})
    nd = compute_nav_drift(live_nav=nav_live, shadow_nav=nav_shad)
    assert nd.overlapping_sessions == 2
    assert nd.tracking_diff_pct == pytest.approx(-0.1)


def test_html_report_renders_all_six_screens_and_escapes_inputs(tmp_path: Path) -> None:
    store = SQLiteLedgerStore(tmp_path / "ledger.sqlite")
    chain = verify_ledger_chain(store)
    qrep = QualityReport(date(2026, 12, 31), True, False, (CheckResult("freshness_bars", True, "OK"),))
    reg = RegimeSnapshot(date(2026, 12, 31), "ON", 65.0, 1.0, False, 24000.0, 22500.0)
    orders = (PlannedOrder(date(2026, 12, 31), "TCS", "BUY", 10, "limit_at_open", 4120.0, "REBALANCE_BUY"),)
    lot = TaxLot("L1", "<script>alert(1)</script>", date(2026, 5, 1), 10, 1000.0, 5.0, 10.0, 10)

    ctx = ReportContext(
        trade_date=date(2026, 12, 31),
        run_id="nightly-2026-12-31",
        git_commit="c763bc7",
        config_hash="abcd1234",
        data_hash="efgh5678",
        nav=1_050_000.0,
        cash=250_000.0,
        drawdown_pct=1.2,
        effective_exposure=1.0,
        kill_switch_active=False,
        monthly_buy_frozen=False,
        quality=qrep,
        regime=reg,
        orders=orders,
        open_lots=(lot,),
        close_map={"TCS": 4100.0},
        chain_status=chain,
        trial_count=3,
    )
    html_str = render_html_report(ctx)
    assert "1. Today — Action Order Sheet" in html_str
    assert "2. Portfolio — Tax Lots" in html_str
    assert "3. Rebalance Preview" in html_str
    assert "4. Research &amp; Promotion Gates" in html_str
    assert "5. Ledger Integrity" in html_str
    assert "6. System Health" in html_str
    assert "<script>alert(1)</script>" not in html_str
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_str

    tg = format_daily_telegram_summary(
        trade_date=date(2026, 12, 31),
        nav=1_050_000.0,
        drawdown_pct=1.2,
        effective_exposure=0.5,
        quality=QualityReport(date(2026, 12, 31), False, True, ()),
        regime=reg,
        orders=(),
        prior_exposure=1.0,
        kill_switch_active=True,
    )
    assert "NO TRADE" in tg
    assert "Exposure E changed 100% -> 50%" in tg
    assert "Kill switch active" in tg
