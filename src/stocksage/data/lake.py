"""DuckDB + Parquet data lake with idempotent key-based upserts and snapshot hashing."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from stocksage.data.schema import LAKE_TABLES


def _atomic_replace(tmp_path: Path, target: Path, attempts: int = 8) -> None:
    """Replace target file atomically, retrying briefly on transient Windows file locks."""
    for attempt in range(attempts):
        try:
            tmp_path.replace(target)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.04 * (attempt + 1))


class DuckDBLake:
    """Manages Parquet datasets under ``lake_dir`` and queries them with DuckDB."""

    def __init__(self, lake_dir: str | Path) -> None:
        self.lake_dir = Path(lake_dir)
        self.lake_dir.mkdir(parents=True, exist_ok=True)

    def table_path(self, table_name: str) -> Path:
        if table_name not in LAKE_TABLES:
            raise KeyError(f"Unknown lake table: {table_name}")
        return self.lake_dir / f"{table_name}.parquet"

    def upsert(self, table_name: str, df: pd.DataFrame) -> int:
        """Idempotently upsert ``df`` into ``table_name`` keyed by its schema primary key."""
        schema, key_cols = LAKE_TABLES[table_name]
        incoming = _normalize_dataframe(df, schema)
        target = self.table_path(table_name)

        if target.exists():
            existing = pq.read_table(target).to_pandas()
            combined = pd.concat([existing, incoming], ignore_index=True)
        else:
            combined = incoming

        if not combined.empty:
            combined = combined.drop_duplicates(subset=list(key_cols), keep="last")
            combined = combined.sort_values(list(key_cols)).reset_index(drop=True)

        arrow_tbl = pa.Table.from_pandas(combined, schema=schema, preserve_index=False)
        tmp_path = target.with_suffix(".parquet.tmp")
        pq.write_table(arrow_tbl, tmp_path, compression="zstd")
        _atomic_replace(tmp_path, target)
        return len(incoming)

    def replace(self, table_name: str, df: pd.DataFrame) -> int:
        """Atomically overwrite ``table_name`` with ``df`` validated against its schema."""
        schema, key_cols = LAKE_TABLES[table_name]
        normalized = _normalize_dataframe(df, schema)
        if not normalized.empty:
            normalized = normalized.drop_duplicates(subset=list(key_cols), keep="last")
            normalized = normalized.sort_values(list(key_cols)).reset_index(drop=True)

        target = self.table_path(table_name)
        arrow_tbl = pa.Table.from_pandas(normalized, schema=schema, preserve_index=False)
        tmp_path = target.with_suffix(".parquet.tmp")
        pq.write_table(arrow_tbl, tmp_path, compression="zstd")
        _atomic_replace(tmp_path, target)
        return len(normalized)

    def read_df(self, table_name: str) -> pd.DataFrame:
        """Return the entire lake table as a pandas DataFrame (or empty typed DataFrame)."""
        schema, _ = LAKE_TABLES[table_name]
        target = self.table_path(table_name)
        if not target.exists():
            return schema.empty_table().to_pandas()
        return pq.read_table(target).to_pandas()

    def query(self, sql: str, params: list[object] | None = None) -> pd.DataFrame:
        """Execute read-only SQL over an in-memory DuckDB connection with lake views registered."""
        con = duckdb.connect(":memory:")
        try:
            for name in LAKE_TABLES:
                path = self.table_path(name)
                if path.exists():
                    quoted_path = str(path).replace("'", "''")
                    con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{quoted_path}')")
            return con.execute(sql, params or []).df()
        finally:
            con.close()

    def snapshot_hash(self, tables: tuple[str, ...] = ("bars_raw", "corp_actions", "index_levels")) -> str:
        """Compute deterministic SHA-256 over the specified Parquet artifacts for run provenance."""
        h = hashlib.sha256()
        for name in sorted(tables):
            path = self.table_path(name)
            h.update(name.encode("utf-8"))
            if path.exists():
                h.update(path.read_bytes())
            else:
                h.update(b"<missing>")
        return h.hexdigest()


def _normalize_dataframe(df: pd.DataFrame, schema: pa.Schema) -> pd.DataFrame:
    expected_cols = [field.name for field in schema]
    missing = [col for col in expected_cols if col not in df.columns]
    if missing:
        raise ValueError(f"Missing required columns for lake table: {missing}")

    out = df[expected_cols].copy()
    for field in schema:
        name = field.name
        if pa.types.is_date(field.type):
            out[name] = pd.to_datetime(out[name]).dt.date
        elif pa.types.is_float64(field.type):
            out[name] = out[name].astype("float64")
        elif pa.types.is_int64(field.type):
            out[name] = out[name].astype("int64")
        elif pa.types.is_int32(field.type):
            out[name] = out[name].astype("Int32")
        elif pa.types.is_boolean(field.type):
            out[name] = out[name].astype("bool")
        elif pa.types.is_string(field.type):
            out[name] = out[name].astype(str)
    return out
