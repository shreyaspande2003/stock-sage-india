"""Canonical PyArrow schemas matching Section 6.2 of the StockSage 2 specification."""

from __future__ import annotations

import pyarrow as pa

BARS_RAW_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("date", pa.date32(), nullable=False),
        pa.field("open", pa.float64(), nullable=False),
        pa.field("high", pa.float64(), nullable=False),
        pa.field("low", pa.float64(), nullable=False),
        pa.field("close", pa.float64(), nullable=False),
        pa.field("prev_close", pa.float64(), nullable=True),
        pa.field("volume", pa.int64(), nullable=False),
        pa.field("value", pa.float64(), nullable=False),
        pa.field("series", pa.string(), nullable=False),
        pa.field("isin", pa.string(), nullable=False),
        pa.field("source", pa.string(), nullable=False),
        pa.field("file_hash", pa.string(), nullable=False),
    ]
)

CORP_ACTIONS_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("ex_date", pa.date32(), nullable=False),
        pa.field("type", pa.string(), nullable=False),
        pa.field("ratio", pa.float64(), nullable=False),
        pa.field("amount", pa.float64(), nullable=False),
        pa.field("source", pa.string(), nullable=False),
    ]
)

BARS_ADJ_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("date", pa.date32(), nullable=False),
        pa.field("adj_close", pa.float64(), nullable=False),
        pa.field("adj_factor", pa.float64(), nullable=False),
    ]
)

INDEX_LEVELS_SCHEMA = pa.schema(
    [
        pa.field("index", pa.string(), nullable=False),
        pa.field("date", pa.date32(), nullable=False),
        pa.field("level", pa.float64(), nullable=False),
        pa.field("is_total_return", pa.bool_(), nullable=False),
    ]
)

UNIVERSE_PIT_SCHEMA = pa.schema(
    [
        pa.field("date", pa.date32(), nullable=False),
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("eligible", pa.bool_(), nullable=False),
        pa.field("traded_value_rank", pa.int32(), nullable=True),
        pa.field("reasons", pa.string(), nullable=False),
    ]
)

SIGNALS_SCHEMA = pa.schema(
    [
        pa.field("date", pa.date32(), nullable=False),
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("r6", pa.float64(), nullable=True),
        pa.field("r12", pa.float64(), nullable=True),
        pa.field("vol", pa.float64(), nullable=True),
        pa.field("score", pa.float64(), nullable=True),
        pa.field("rank", pa.int32(), nullable=True),
        pa.field("flags", pa.string(), nullable=False),
    ]
)

REGIME_SCHEMA = pa.schema(
    [
        pa.field("date", pa.date32(), nullable=False),
        pa.field("trend_state", pa.string(), nullable=False),
        pa.field("breadth", pa.float64(), nullable=False),
        pa.field("exposure_E", pa.float64(), nullable=False),
        pa.field("crash_guard", pa.bool_(), nullable=False),
    ]
)

LAKE_TABLES: dict[str, tuple[pa.Schema, tuple[str, ...]]] = {
    "bars_raw": (BARS_RAW_SCHEMA, ("symbol", "date")),
    "corp_actions": (CORP_ACTIONS_SCHEMA, ("symbol", "ex_date", "type")),
    "bars_adj": (BARS_ADJ_SCHEMA, ("symbol", "date")),
    "index_levels": (INDEX_LEVELS_SCHEMA, ("index", "date", "is_total_return")),
    "universe_pit": (UNIVERSE_PIT_SCHEMA, ("date", "symbol")),
    "signals": (SIGNALS_SCHEMA, ("date", "symbol")),
    "regime": (REGIME_SCHEMA, ("date",)),
}
