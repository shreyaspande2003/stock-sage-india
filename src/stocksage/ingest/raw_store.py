"""Immutable raw download storage, SHA-256 verification, and manual-drop discovery."""

from __future__ import annotations

import hashlib
import io
import time
import zipfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx
import pandas as pd

DEFAULT_NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}


@dataclass(frozen=True, slots=True)
class RawFileRecord:
    path: Path
    rel_path: str
    file_hash: str
    already_existed: bool


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class RawArchiveStore:
    """Stores raw exchange downloads once with SHA-256 immutability guarantees."""

    def __init__(self, raw_dir: str | Path, manual_drop_dir: str | Path | None = None) -> None:
        self.raw_dir = Path(raw_dir)
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.manual_drop_dir = Path(manual_drop_dir) if manual_drop_dir else None
        if self.manual_drop_dir is not None:
            self.manual_drop_dir.mkdir(parents=True, exist_ok=True)

    def store_bytes(self, rel_path: str | Path, data: bytes) -> RawFileRecord:
        rel = Path(rel_path)
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError(f"rel_path must stay inside raw_dir: {rel_path}")

        target = self.raw_dir / rel
        digest = sha256_bytes(data)

        if target.exists():
            existing_digest = sha256_bytes(target.read_bytes())
            if existing_digest != digest:
                raise FileExistsError(
                    f"Immutable raw file conflict at {target}: "
                    f"existing={existing_digest[:12]}, new={digest[:12]}"
                )
            return RawFileRecord(
                path=target,
                rel_path=rel.as_posix(),
                file_hash=digest,
                already_existed=True,
            )

        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
        return RawFileRecord(
            path=target,
            rel_path=rel.as_posix(),
            file_hash=digest,
            already_existed=False,
        )

    def discover_manual_drop(self, suffixes: tuple[str, ...] = (".zip", ".csv")) -> list[Path]:
        if self.manual_drop_dir is None or not self.manual_drop_dir.exists():
            return []
        files = [
            p
            for p in sorted(self.manual_drop_dir.iterdir())
            if p.is_file() and p.suffix.lower() in suffixes
        ]
        return files


class NseHttpClient:
    """Polite NSE archive fetcher with cookie warmup, throttling, and bounded retries."""

    def __init__(
        self,
        timeout_seconds: float = 15.0,
        max_retries: int = 3,
        retry_backoff_seconds: float = 2.0,
        request_delay_seconds: float = 0.75,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.retry_backoff_seconds = retry_backoff_seconds
        self.request_delay_seconds = request_delay_seconds

    def fetch_bytes(self, url: str, warmup_url: str = "https://www.nseindia.com") -> bytes:
        last_exc: Exception | None = None
        with httpx.Client(
            headers=DEFAULT_NSE_HEADERS,
            timeout=self.timeout_seconds,
            follow_redirects=True,
        ) as client:
            if warmup_url:
                try:
                    client.get(warmup_url)
                except httpx.HTTPError:
                    # Warmup failure is non-fatal if direct archive host accepts the request.
                    pass

            for attempt in range(self.max_retries + 1):
                if attempt > 0:
                    time.sleep(self.retry_backoff_seconds * attempt)
                elif self.request_delay_seconds > 0:
                    time.sleep(self.request_delay_seconds)
                try:
                    resp = client.get(url)
                    if resp.status_code == 200 and resp.content:
                        return resp.content
                    last_exc = RuntimeError(f"HTTP {resp.status_code} for {url}")
                except httpx.HTTPError as exc:
                    last_exc = exc

        raise RuntimeError(f"Failed fetching NSE archive {url}: {last_exc}")


def extract_single_csv_dataframe(payload: bytes) -> pd.DataFrame:
    """Read raw CSV or single-entry ZIP bytes into a whitespace-trimmed DataFrame."""
    raw = payload
    if zipfile.is_zipfile(io.BytesIO(payload)):
        with zipfile.ZipFile(io.BytesIO(payload)) as zf:
            csv_members = [n for n in zf.namelist() if n.lower().endswith(".csv")]
            if not csv_members:
                members = zf.namelist()
                if not members:
                    raise ValueError("Bhavcopy ZIP archive is empty")
                member = members[0]
            else:
                member = csv_members[0]
            with zf.open(member) as fh:
                raw = fh.read()

    df = pd.read_csv(io.BytesIO(raw))
    df.columns = [str(col).strip() for col in df.columns]
    for col in df.select_dtypes(include=["object", "string"]).columns:
        df[col] = df[col].astype("string").str.strip()
    return df


def finalize_bars_raw(
    rows: pd.DataFrame,
    *,
    source: str,
    file_hash: str,
    trade_date_override: date | None = None,
) -> pd.DataFrame:
    """Ensure parsed bhavcopy data conforms strictly to the canonical bars_raw schema."""
    if rows.empty:
        return pd.DataFrame(
            columns=[
                "symbol",
                "date",
                "open",
                "high",
                "low",
                "close",
                "prev_close",
                "volume",
                "value",
                "series",
                "isin",
                "source",
                "file_hash",
            ]
        )

    out = rows.copy()
    if trade_date_override is not None:
        out["date"] = trade_date_override
    else:
        out["date"] = pd.to_datetime(out["date"], format="mixed").dt.date

    out["symbol"] = out["symbol"].astype(str).str.strip()
    out["series"] = out["series"].astype(str).str.strip()
    out["isin"] = out["isin"].fillna("").astype(str).str.strip()
    for col in ("open", "high", "low", "close", "value"):
        out[col] = pd.to_numeric(out[col], errors="coerce").astype("float64")
    if "prev_close" in out.columns:
        out["prev_close"] = pd.to_numeric(out["prev_close"], errors="coerce").astype("float64")
    else:
        out["prev_close"] = float("nan")
    out["volume"] = pd.to_numeric(out["volume"], errors="coerce").fillna(0).astype("int64")
    out["source"] = source
    out["file_hash"] = file_hash
    out = out.dropna(subset=["symbol", "date", "open", "high", "low", "close"])
    return out.reset_index(drop=True)
