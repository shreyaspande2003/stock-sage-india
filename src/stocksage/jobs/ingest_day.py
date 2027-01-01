"""Shared single-day ingestion workflow for backfill and nightly jobs."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import httpx

from stocksage.data.lake import DuckDBLake
from stocksage.data.sqlite_store import SQLiteLedgerStore
from stocksage.ingest.corp_actions import compute_adj_series, fetch_nse_corp_actions
from stocksage.ingest.indices import (
    nse_daily_indices_url,
    parse_index_csv,
    parse_nse_daily_indices_csv,
)
from stocksage.ingest.nse_legacy import legacy_bhavcopy_url, parse_legacy_bhavcopy
from stocksage.ingest.nse_udiff import parse_udiff_bhavcopy, udiff_bhavcopy_url
from stocksage.ingest.raw_store import NseHttpClient, RawArchiveStore

logger = logging.getLogger(__name__)

UDIFF_SWITCH_DATE = date(2024, 7, 8)
_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


@dataclass(frozen=True, slots=True)
class DayIngestResult:
    trade_date: date
    bhavcopy_rows: int
    index_rows: int
    corp_action_rows: int
    source: str
    status: str


def _find_manual_drop_file(manual_dir: Path | None, pattern_substr: str) -> Path | None:
    if manual_dir is None or not manual_dir.exists():
        return None
    for path in sorted(manual_dir.iterdir()):
        if path.is_file() and pattern_substr.lower() in path.name.lower():
            return path
    return None


def _record_raw_file(
    store: SQLiteLedgerStore,
    *,
    file_hash: str,
    rel_path: str,
    source: str,
    trade_date: date,
    row_count: int,
) -> None:
    with store.connect() as con:
        con.execute(
            """
            INSERT OR IGNORE INTO raw_files (file_hash, rel_path, source, trade_date, row_count, ingested_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (file_hash, rel_path, source, trade_date.isoformat(), row_count, datetime.now(UTC).isoformat()),
        )


def ingest_manual_tri_csvs(
    raw_store: RawArchiveStore,
    lake: DuckDBLake,
) -> int:
    """Import any manually exported TRI CSVs placed in ``data/manual_drop/``.

    Recognized filename markers:
    - ``NIFTY500`` / ``NIFTY_500`` -> ``NIFTY_500`` (TRI)
    - ``MOMENTUM`` / ``NIFTY200_MOMENTUM_30`` -> ``NIFTY200_MOMENTUM_30`` (TRI)
    """
    total_rows = 0
    for path in raw_store.discover_manual_drop(suffixes=(".csv",)):
        upper = path.name.upper()
        if "MOMENTUM" in upper:
            idx_name = "NIFTY200_MOMENTUM_30"
        elif "NIFTY" in upper and "500" in upper:
            idx_name = "NIFTY_500"
        else:
            continue
        payload = path.read_bytes()
        raw_store.store_bytes(f"manual_tri/{path.name}", payload)
        df = parse_index_csv(payload, index_name=idx_name, is_total_return=True)
        total_rows += lake.upsert("index_levels", df)
    return total_rows


def ingest_trading_day(
    *,
    trade_date: date,
    raw_store: RawArchiveStore,
    lake: DuckDBLake,
    store: SQLiteLedgerStore,
    http_client: NseHttpClient | None = None,
    allowed_series: tuple[str, ...] = ("EQ",),
    fetch_indices: bool = True,
    fetch_corp_actions: bool = False,
) -> DayIngestResult:
    """Idempotently ingest bhavcopy, optional daily index CSV, and optional corporate actions."""
    client = http_client or NseHttpClient()
    is_udiff = trade_date >= UDIFF_SWITCH_DATE

    if is_udiff:
        marker = f"BhavCopy_NSE_CM_0_0_0_{trade_date.strftime('%Y%m%d')}"
        rel_path = f"nse_udiff/{trade_date.year}/{marker}_F_0000.csv.zip"
        url = udiff_bhavcopy_url(trade_date)
        parser = parse_udiff_bhavcopy
        src_name = "nse_udiff"
    else:
        mmm = _MONTHS[trade_date.month - 1]
        marker = f"cm{trade_date.day:02d}{mmm}{trade_date.year}bhav"
        rel_path = f"nse_legacy/{trade_date.year}/{mmm}/{marker}.csv.zip"
        url = legacy_bhavcopy_url(trade_date)
        parser = parse_legacy_bhavcopy
        src_name = "nse_legacy"

    manual_file = _find_manual_drop_file(raw_store.manual_drop_dir, marker)
    if manual_file is not None:
        raw_bytes = manual_file.read_bytes()
        src_label = f"{src_name}_manual"
    else:
        raw_bytes = client.fetch_bytes(url)
        src_label = src_name

    rec = raw_store.store_bytes(rel_path, raw_bytes)
    bars_df = parser(raw_bytes, file_hash=rec.file_hash, allowed_series=allowed_series, trade_date_override=trade_date)
    bars_count = lake.upsert("bars_raw", bars_df)
    _record_raw_file(
        store,
        file_hash=rec.file_hash,
        rel_path=rec.rel_path,
        source=src_label,
        trade_date=trade_date,
        row_count=bars_count,
    )

    idx_count = 0
    if fetch_indices:
        idx_marker = f"ind_close_all_{trade_date.strftime('%d%m%Y')}"
        idx_manual = _find_manual_drop_file(raw_store.manual_drop_dir, idx_marker)
        try:
            idx_bytes = idx_manual.read_bytes() if idx_manual else client.fetch_bytes(nse_daily_indices_url(trade_date))
            raw_store.store_bytes(f"nse_indices/{trade_date.year}/{idx_marker}.csv", idx_bytes)
            idx_df = parse_nse_daily_indices_csv(idx_bytes)
            if not idx_df.empty:
                idx_count = lake.upsert("index_levels", idx_df)
        except (httpx.HTTPError, OSError, RuntimeError, ValueError) as exc:
            # Missing index CSV on an older historical date will fail closed at quality_gate unless TRI CSV exists.
            logger.debug("Daily index fetch skipped for %s: %s", trade_date, exc)

    ca_count = 0
    if fetch_corp_actions:
        raw_ca, ca_df = fetch_nse_corp_actions(trade_date, trade_date)
        raw_store.store_bytes(f"corp_actions/{trade_date.isoformat()}.json", raw_ca)
        if not ca_df.empty:
            ca_count = lake.upsert("corp_actions", ca_df)

    # Keep bars_adj synchronized with updated raw bars & corporate actions.
    adj_df = compute_adj_series(lake.read_df("bars_raw"), lake.read_df("corp_actions"))
    if not adj_df.empty:
        lake.replace("bars_adj", adj_df)

    return DayIngestResult(
        trade_date=trade_date,
        bhavcopy_rows=bars_count,
        index_rows=idx_count,
        corp_action_rows=ca_count,
        source=src_label,
        status="OK",
    )
