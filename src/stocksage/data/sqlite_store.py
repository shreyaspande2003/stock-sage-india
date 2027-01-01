"""SQLite transactional state store for order sheets, fills, tax lots, NAV, runs, and ledger chain."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS raw_files (
    file_hash TEXT PRIMARY KEY,
    rel_path TEXT NOT NULL,
    source TEXT NOT NULL,
    trade_date TEXT,
    row_count INTEGER NOT NULL,
    ingested_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS order_sheet (
    date TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    qty INTEGER NOT NULL CHECK (qty > 0),
    order_type TEXT NOT NULL,
    limit_price REAL,
    reason TEXT NOT NULL,
    stop_level REAL,
    PRIMARY KEY (date, symbol, side)
);

CREATE TABLE IF NOT EXISTS fills (
    fill_id TEXT PRIMARY KEY,
    date TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    qty INTEGER NOT NULL CHECK (qty > 0),
    price REAL NOT NULL CHECK (price > 0),
    charges REAL NOT NULL CHECK (charges >= 0),
    brokerage REAL NOT NULL DEFAULT 0.0,
    stt REAL NOT NULL DEFAULT 0.0,
    exchange_fee REAL NOT NULL DEFAULT 0.0,
    sebi_fee REAL NOT NULL DEFAULT 0.0,
    stamp_duty REAL NOT NULL DEFAULT 0.0,
    gst REAL NOT NULL DEFAULT 0.0,
    dp_charge REAL NOT NULL DEFAULT 0.0,
    source TEXT NOT NULL DEFAULT 'engine'
);

CREATE TABLE IF NOT EXISTS tax_lots (
    lot_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    buy_date TEXT NOT NULL,
    qty INTEGER NOT NULL CHECK (qty > 0),
    cost REAL NOT NULL CHECK (cost > 0),
    buy_charges_deductible REAL NOT NULL DEFAULT 0.0,
    buy_stt REAL NOT NULL DEFAULT 0.0,
    remaining INTEGER NOT NULL CHECK (remaining >= 0)
);

CREATE TABLE IF NOT EXISTS nav_daily (
    date TEXT PRIMARY KEY,
    nav REAL NOT NULL,
    cash REAL NOT NULL,
    exposure REAL NOT NULL,
    drawdown REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    git_commit TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    data_hash TEXT NOT NULL,
    started TEXT NOT NULL,
    finished TEXT,
    status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ledger_chain (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    chain_hash TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);

CREATE TABLE IF NOT EXISTS alert_records (
    alert_id TEXT PRIMARY KEY,
    dedupe_key TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW', 'INFO')),
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    why_relevant TEXT NOT NULL,
    affected_symbols TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'UNREAD' CHECK (state IN ('UNREAD', 'ACKNOWLEDGED', 'MUTED', 'SNOOZED')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS research_notes (
    note_id TEXT PRIMARY KEY,
    symbol TEXT,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


class SQLiteLedgerStore:
    """Thin transactional wrapper around ``data/ledger.sqlite``."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON;")
        return con

    def init_schema(self) -> None:
        with self.connect() as con:
            con.executescript(SCHEMA_SQL)

    def table_names(self) -> list[str]:
        with self.connect() as con:
            rows = con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            return [row["name"] for row in rows]
