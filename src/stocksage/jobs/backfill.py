"""Historical backfill runner across NSE UDiFF, legacy archives, and manual TRI drops."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import httpx

from stocksage.config import load_config
from stocksage.data.lake import DuckDBLake
from stocksage.data.sqlite_store import SQLiteLedgerStore
from stocksage.ingest.corp_actions import compute_adj_series, fetch_nse_corp_actions
from stocksage.ingest.raw_store import NseHttpClient, RawArchiveStore
from stocksage.jobs.ingest_day import ingest_manual_tri_csvs, ingest_trading_day

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class BackfillSummary:
    start_date: date
    end_date: date
    ingested_days: int
    skipped_existing_days: int
    failed_or_holiday_days: int
    manual_tri_rows: int


def run_backfill(
    repo_root: str | Path,
    *,
    start_date: date,
    end_date: date,
    fetch_corp_actions: bool = True,
) -> BackfillSummary:
    """Idempotently backfill ``start_date..end_date`` weekdays into Parquet lake & SQLite raw manifest."""
    root = Path(repo_root).resolve()
    cfg = load_config(root)
    raw_store = RawArchiveStore(root / cfg.base.paths.raw_dir, root / cfg.base.paths.manual_drop_dir)
    lake = DuckDBLake(root / cfg.base.paths.lake_dir)
    store = SQLiteLedgerStore(root / cfg.base.paths.sqlite_path)
    client = NseHttpClient(
        timeout_seconds=cfg.base.ingest.timeout_seconds,
        max_retries=cfg.base.ingest.max_retries,
        retry_backoff_seconds=cfg.base.ingest.retry_backoff_seconds,
        request_delay_seconds=cfg.base.ingest.request_delay_seconds,
    )

    manual_tri_rows = ingest_manual_tri_csvs(raw_store, lake)

    if fetch_corp_actions:
        cur_ca = start_date
        while cur_ca <= end_date:
            chunk_end = min(end_date, cur_ca + timedelta(days=90))
            try:
                raw_json, ca_df = fetch_nse_corp_actions(cur_ca, chunk_end)
                raw_store.store_bytes(f"corp_actions/{cur_ca.isoformat()}_{chunk_end.isoformat()}.json", raw_json)
                if not ca_df.empty:
                    lake.upsert("corp_actions", ca_df)
            except (httpx.HTTPError, OSError, RuntimeError, ValueError) as exc:
                logger.warning("Corp actions chunk %s..%s failed: %s", cur_ca, chunk_end, exc)
            cur_ca = chunk_end + timedelta(days=1)

    with store.connect() as con:
        existing_dates = {
            str(r["trade_date"])
            for r in con.execute("SELECT DISTINCT trade_date FROM raw_files WHERE trade_date IS NOT NULL").fetchall()
        }

    ingested = 0
    skipped = 0
    missed = 0
    series_tuple = tuple(cfg.base.ingest.default_series)

    cur = start_date
    while cur <= end_date:
        if cur.weekday() >= 5:
            cur += timedelta(days=1)
            continue
        if cur.isoformat() in existing_dates:
            skipped += 1
            cur += timedelta(days=1)
            continue
        try:
            ingest_trading_day(
                trade_date=cur,
                raw_store=raw_store,
                lake=lake,
                store=store,
                http_client=client,
                allowed_series=series_tuple,
                fetch_indices=True,
                fetch_corp_actions=False,
            )
            ingested += 1
        except (httpx.HTTPError, OSError, RuntimeError, ValueError) as exc:
            logger.debug("Skipping %s (holiday/unavailable): %s", cur, exc)
            missed += 1
        cur += timedelta(days=1)

    adj_df = compute_adj_series(lake.read_df("bars_raw"), lake.read_df("corp_actions"))
    if not adj_df.empty:
        lake.replace("bars_adj", adj_df)

    return BackfillSummary(
        start_date=start_date,
        end_date=end_date,
        ingested_days=ingested,
        skipped_existing_days=skipped,
        failed_or_holiday_days=missed,
        manual_tri_rows=manual_tri_rows,
    )
