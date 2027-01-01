"""Append-only SHA-256 hash-chained ledger and tamper detection (§4.7, §6.2)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from stocksage.data.sqlite_store import SQLiteLedgerStore

GENESIS_HASH = "0" * 64


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    seq: int
    run_id: str
    payload_hash: str
    prev_hash: str
    chain_hash: str


@dataclass(frozen=True, slots=True)
class ChainVerificationResult:
    valid: bool
    length: int
    latest_chain_hash: str
    error: str | None = None


def canonical_json(data: object) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


def canonical_payload_hash(payload: dict) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def compute_chain_hash(seq: int, run_id: str, payload_hash: str, prev_hash: str) -> str:
    material = f"{seq}|{run_id}|{payload_hash}|{prev_hash}".encode()
    return hashlib.sha256(material).hexdigest()


def append_ledger_record(
    store: SQLiteLedgerStore,
    *,
    run_id: str,
    git_commit: str,
    config_hash: str,
    data_hash: str,
    status: str,
    payload: dict,
    jsonl_backup_path: str | Path | None = None,
) -> LedgerEntry:
    """Record run provenance and append one hash-chained ledger link in SQLite (+ optional JSONL)."""
    payload_hash = canonical_payload_hash(payload)
    now_iso = datetime.now(UTC).isoformat()

    with store.connect() as con:
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            """
            INSERT OR REPLACE INTO runs (run_id, git_commit, config_hash, data_hash, started, finished, status)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (run_id, git_commit, config_hash, data_hash, now_iso, now_iso, status),
        )
        last = con.execute(
            "SELECT seq, chain_hash FROM ledger_chain ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        next_seq = (int(last["seq"]) + 1) if last else 1
        prev_hash = str(last["chain_hash"]) if last else GENESIS_HASH
        chain_hash = compute_chain_hash(next_seq, run_id, payload_hash, prev_hash)
        con.execute(
            """
            INSERT INTO ledger_chain (seq, run_id, payload_hash, prev_hash, chain_hash)
            VALUES (?, ?, ?, ?, ?)
            """,
            (next_seq, run_id, payload_hash, prev_hash, chain_hash),
        )

    entry = LedgerEntry(
        seq=next_seq,
        run_id=run_id,
        payload_hash=payload_hash,
        prev_hash=prev_hash,
        chain_hash=chain_hash,
    )

    if jsonl_backup_path is not None:
        mirror = Path(jsonl_backup_path)
        mirror.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "seq": entry.seq,
            "run_id": entry.run_id,
            "git_commit": git_commit,
            "config_hash": config_hash,
            "data_hash": data_hash,
            "payload_hash": entry.payload_hash,
            "prev_hash": entry.prev_hash,
            "chain_hash": entry.chain_hash,
            "payload": payload,
        }
        with mirror.open("a", encoding="utf-8") as fh:
            fh.write(canonical_json(record) + "\n")

    return entry


def verify_ledger_chain(
    store: SQLiteLedgerStore,
    *,
    jsonl_backup_path: str | Path | None = None,
) -> ChainVerificationResult:
    """Verify hash continuity across every row of ``ledger_chain`` (and optional JSONL mirror)."""
    with store.connect() as con:
        rows = con.execute(
            "SELECT seq, run_id, payload_hash, prev_hash, chain_hash FROM ledger_chain ORDER BY seq ASC"
        ).fetchall()

    if not rows:
        return ChainVerificationResult(valid=True, length=0, latest_chain_hash=GENESIS_HASH)

    expected_prev = GENESIS_HASH
    expected_seq = 1
    for row in rows:
        seq = int(row["seq"])
        run_id = str(row["run_id"])
        p_hash = str(row["payload_hash"])
        prev_h = str(row["prev_hash"])
        ch_h = str(row["chain_hash"])

        if seq != expected_seq:
            return ChainVerificationResult(False, len(rows), expected_prev, f"Non-contiguous seq={seq}, expected={expected_seq}")
        if prev_h != expected_prev:
            return ChainVerificationResult(False, len(rows), expected_prev, f"Broken prev_hash at seq={seq}")
        recomputed = compute_chain_hash(seq, run_id, p_hash, prev_h)
        if ch_h != recomputed:
            return ChainVerificationResult(False, len(rows), expected_prev, f"Tampered chain_hash at seq={seq}")

        expected_prev = ch_h
        expected_seq += 1

    if jsonl_backup_path is not None and Path(jsonl_backup_path).exists():
        lines = [line for line in Path(jsonl_backup_path).read_text(encoding="utf-8").splitlines() if line.strip()]
        if len(lines) != len(rows):
            return ChainVerificationResult(
                False, len(rows), expected_prev, f"JSONL mirror count {len(lines)} != SQLite rows {len(rows)}"
            )
        for idx, line in enumerate(lines):
            rec = json.loads(line)
            if int(rec["seq"]) != int(rows[idx]["seq"]) or str(rec["chain_hash"]) != str(rows[idx]["chain_hash"]):
                return ChainVerificationResult(
                    False, len(rows), expected_prev, f"JSONL mismatch vs SQLite at seq={rows[idx]['seq']}"
                )
            if canonical_payload_hash(rec["payload"]) != str(rows[idx]["payload_hash"]):
                return ChainVerificationResult(
                    False, len(rows), expected_prev, f"JSONL payload tampered at seq={rows[idx]['seq']}"
                )

    return ChainVerificationResult(valid=True, length=len(rows), latest_chain_hash=expected_prev)
