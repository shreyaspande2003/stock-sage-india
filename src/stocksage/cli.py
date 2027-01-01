"""Command-line interface for StockSage 2 operations, backfill, validation, and reconciliation."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from stocksage.config import load_config
from stocksage.data.sqlite_store import SQLiteLedgerStore
from stocksage.jobs import (
    build_weekly_summary,
    run_backfill,
    run_nightly_for_date,
    run_rebalance_preview,
)
from stocksage.ledger import import_fills_csv, reconcile_sheet_vs_fills, verify_ledger_chain


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stocksage", description="StockSage 2 CLI")
    parser.add_argument("--root", default=".", help="Repository root path")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_bf = sub.add_parser("backfill", help="Backfill NSE bhavcopies, indices, and corporate actions")
    p_bf.add_argument("--start", required=True, help="Start date YYYY-MM-DD")
    p_bf.add_argument("--end", required=True, help="End date YYYY-MM-DD")
    p_bf.add_argument("--no-corp-actions", action="store_true")

    p_n = sub.add_parser("nightly", help="Run fail-closed nightly EOD pipeline")
    p_n.add_argument("--date", required=True, help="Trade date YYYY-MM-DD")
    p_n.add_argument("--capital", type=float, default=1_000_000.0)
    p_n.add_argument("--rebalance", action="store_true")
    p_n.add_argument("--telegram", action="store_true")

    p_prev = sub.add_parser("preview", help="Run what-if rebalance preview")
    p_prev.add_argument("--date", required=True, help="Trade date YYYY-MM-DD")

    p_wk = sub.add_parser("weekly", help="Generate Sunday weekly report summary")
    p_wk.add_argument("--date", required=True, help="As-of date YYYY-MM-DD")

    p_imp = sub.add_parser("import-fills", help="Import executed fills CSV into SQLite")
    p_imp.add_argument("csv_path", help="Path to contract-note fills CSV")

    p_rec = sub.add_parser("reconcile", help="Reconcile planned order_sheet vs executed fills")
    p_rec.add_argument("--sheet-date", required=True, help="Decision sheet date YYYY-MM-DD")
    p_rec.add_argument("--fill-date", required=True, help="Execution date YYYY-MM-DD")

    sub.add_parser("verify-chain", help="Verify hash-chained ledger integrity")

    args = parser.parse_args(argv)
    root = Path(args.root).resolve()

    if args.cmd == "backfill":
        res = run_backfill(
            root,
            start_date=date.fromisoformat(args.start),
            end_date=date.fromisoformat(args.end),
            fetch_corp_actions=not args.no_corp_actions,
        )
        print(json.dumps({"ingested": res.ingested_days, "skipped": res.skipped_existing_days, "missed": res.failed_or_holiday_days, "manual_tri_rows": res.manual_tri_rows}))
        return 0

    if args.cmd == "nightly":
        res = run_nightly_for_date(
            root,
            date.fromisoformat(args.date),
            initial_capital=args.capital,
            is_rebalance_override=True if args.rebalance else None,
            send_telegram=args.telegram,
        )
        print(res.telegram_text)
        print(f"Report: {res.report_path}")
        return 0

    if args.cmd == "preview":
        res = run_rebalance_preview(root, date.fromisoformat(args.date))
        print(f"Preview orders ({len(res.orders)}):")
        for o in res.orders:
            print(f"  {o.side} {o.qty} {o.symbol} @ limit={o.limit_price} ({o.reason})")
        return 0

    if args.cmd == "weekly":
        summary = build_weekly_summary(root, date.fromisoformat(args.date))
        print(json.dumps(summary, indent=2))
        return 0

    cfg = load_config(root)
    store = SQLiteLedgerStore(root / cfg.base.paths.sqlite_path)

    if args.cmd == "import-fills":
        ids = import_fills_csv(store, args.csv_path)
        print(f"Imported {len(ids)} fills.")
        return 0

    if args.cmd == "reconcile":
        rep = reconcile_sheet_vs_fills(
            store,
            sheet_date=date.fromisoformat(args.sheet_date),
            fill_date=date.fromisoformat(args.fill_date),
        )
        print(f"Clean: {rep.clean} | Matched: {rep.matched_count} | Issues: {len(rep.issues)}")
        for issue in rep.issues:
            print(f"  [{issue.issue_type}] {issue.symbol}: {issue.detail}")
        return 0 if rep.clean else 2

    if args.cmd == "verify-chain":
        v = verify_ledger_chain(
            store,
            jsonl_backup_path=root / cfg.base.paths.sqlite_path.parent / "ledger_chain.jsonl",
        )
        print(json.dumps({"valid": v.valid, "length": v.length, "latest_chain_hash": v.latest_chain_hash, "error": v.error}))
        return 0 if v.valid else 2

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
