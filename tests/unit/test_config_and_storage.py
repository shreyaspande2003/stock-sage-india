"""Unit tests for typed YAML config loading, DuckDB Parquet lake, and SQLite ledger schema."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from pydantic import ValidationError

from stocksage.config import CostsConfig, load_config
from stocksage.data import DuckDBLake, SQLiteLedgerStore
from stocksage.ingest import RawArchiveStore

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_load_repo_config_matches_appendix_a_defaults() -> None:
    cfg = load_config(REPO_ROOT)
    mom = cfg.strategy.strategy_momentum

    assert mom.universe.series == ["EQ"]
    assert mom.universe.pool_size == 300
    assert mom.universe.min_price == 50.0
    assert mom.universe.min_median_traded_value_cr == 5.0
    assert mom.score.lookbacks_sessions == [126, 252]
    assert mom.score.weights == [0.5, 0.5]
    assert mom.selection.n == 20
    assert mom.selection.buffer_multiple == 2.0
    assert mom.weights.max_weight == 0.08
    assert mom.weights.trim_above == 0.12
    assert mom.weights.sector_cap == 0.30
    assert cfg.costs.stt.buy_pct == 0.1
    assert cfg.costs.stt.sell_pct == 0.1
    assert cfg.costs.dp_charge.per_sell_scrip_day == 15.93
    assert cfg.tax.capital_gains.stcg_rate == 0.20
    assert cfg.tax.capital_gains.ltcg_rate == 0.125
    assert cfg.tax.capital_gains.ltcg_annual_exemption_inr == 125000.0
    assert cfg.tax.capital_gains.cess_rate == 0.04

    # Canonical config hash must be deterministic across fresh loads.
    assert cfg.canonical_hash() == load_config(REPO_ROOT).canonical_hash()


def test_strict_config_rejects_unknown_keys() -> None:
    with pytest.raises(ValidationError):
        CostsConfig.model_validate({"effective_from": "2026-04-01", "unknown_typo": 123})


def test_duckdb_lake_idempotent_upsert_and_sql_query(tmp_path: Path) -> None:
    lake = DuckDBLake(tmp_path / "lake")
    df = pd.DataFrame(
        [
            {
                "symbol": "TCS",
                "date": date(2026, 12, 30),
                "open": 4100.0,
                "high": 4150.0,
                "low": 4080.0,
                "close": 4135.0,
                "prev_close": 4105.0,
                "volume": 1_200_000,
                "value": 4_962_000_000.0,
                "series": "EQ",
                "isin": "INE467B01029",
                "source": "nse_udiff",
                "file_hash": "abc123",
            }
        ]
    )
    lake.upsert("bars_raw", df)
    hash1 = lake.snapshot_hash(("bars_raw",))

    # Upserting same primary key again keeps row count = 1 and snapshot identical.
    lake.upsert("bars_raw", df)
    res = lake.query("SELECT symbol, close, volume FROM bars_raw WHERE symbol = ?", ["TCS"])
    assert len(res) == 1
    assert float(res.loc[0, "close"]) == 4135.0
    assert lake.snapshot_hash(("bars_raw",)) == hash1


def test_sqlite_ledger_creates_all_spec_tables(tmp_path: Path) -> None:
    store = SQLiteLedgerStore(tmp_path / "ledger.sqlite")
    tables = set(store.table_names())
    assert {
        "raw_files",
        "order_sheet",
        "fills",
        "tax_lots",
        "nav_daily",
        "runs",
        "ledger_chain",
    }.issubset(tables)


def test_raw_archive_immutability_and_manual_drop(tmp_path: Path) -> None:
    raw_store = RawArchiveStore(tmp_path / "raw", tmp_path / "manual_drop")
    rec1 = raw_store.store_bytes("bhav/2026/day1.csv", b"a,b\n1,2\n")
    assert not rec1.already_existed

    rec2 = raw_store.store_bytes("bhav/2026/day1.csv", b"a,b\n1,2\n")
    assert rec2.already_existed
    assert rec2.file_hash == rec1.file_hash

    with pytest.raises(FileExistsError):
        raw_store.store_bytes("bhav/2026/day1.csv", b"a,b\n1,999\n")

    drop_file = tmp_path / "manual_drop" / "BhavCopy_NSE_CM_0_0_0_20261230_F_0000.csv.zip"
    drop_file.write_bytes(b"zipbytes")
    assert raw_store.discover_manual_drop() == [drop_file]
