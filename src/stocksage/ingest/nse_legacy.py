"""Parser and URL helper for legacy NSE CM Bhavcopy archives (prior to 8 Jul 2024)."""

from __future__ import annotations

from datetime import date

import pandas as pd

from stocksage.ingest.raw_store import (
    extract_single_csv_dataframe,
    finalize_bars_raw,
    sha256_bytes,
)

_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
LEGACY_URL_TEMPLATE = (
    "https://archives.nseindia.com/content/historical/EQUITIES/{yyyy}/{mmm}/"
    "cm{dd}{mmm}{yyyy}bhav.csv.zip"
)

LEGACY_REQUIRED_COLUMNS = {
    "SYMBOL",
    "SERIES",
    "OPEN",
    "HIGH",
    "LOW",
    "CLOSE",
    "TOTTRDQTY",
    "TIMESTAMP",
}


def legacy_bhavcopy_url(trade_date: date) -> str:
    mmm = _MONTHS[trade_date.month - 1]
    return LEGACY_URL_TEMPLATE.format(
        yyyy=trade_date.year,
        mmm=mmm,
        dd=f"{trade_date.day:02d}",
    )


def parse_legacy_bhavcopy(
    payload: bytes,
    *,
    file_hash: str | None = None,
    allowed_series: tuple[str, ...] = ("EQ",),
    trade_date_override: date | None = None,
) -> pd.DataFrame:
    """Parse a legacy NSE ``cmDDMMMYYYYbhav.csv`` into canonical ``bars_raw`` format."""
    digest = file_hash or sha256_bytes(payload)
    raw = extract_single_csv_dataframe(payload)
    missing = LEGACY_REQUIRED_COLUMNS - set(raw.columns)
    if missing:
        raise ValueError(f"Invalid legacy bhavcopy; missing columns: {sorted(missing)}")

    series_mask = raw["SERIES"].isin(allowed_series) if allowed_series else pd.Series(True, index=raw.index)
    filtered = raw.loc[series_mask].copy()

    if "TOTTRDVAL" in filtered.columns:
        value_col = filtered["TOTTRDVAL"]
    else:
        value_col = pd.to_numeric(filtered["CLOSE"], errors="coerce") * pd.to_numeric(
            filtered["TOTTRDQTY"], errors="coerce"
        )

    mapped = pd.DataFrame(
        {
            "symbol": filtered["SYMBOL"],
            "date": filtered["TIMESTAMP"],
            "open": filtered["OPEN"],
            "high": filtered["HIGH"],
            "low": filtered["LOW"],
            "close": filtered["CLOSE"],
            "prev_close": filtered["PREVCLOSE"] if "PREVCLOSE" in filtered.columns else float("nan"),
            "volume": filtered["TOTTRDQTY"],
            "value": value_col,
            "series": filtered["SERIES"],
            "isin": filtered["ISIN"] if "ISIN" in filtered.columns else "",
        }
    )
    return finalize_bars_raw(
        mapped,
        source="nse_legacy",
        file_hash=digest,
        trade_date_override=trade_date_override,
    )
