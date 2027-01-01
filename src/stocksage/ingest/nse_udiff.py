"""Parser and URL helper for NSE UDiFF Common Bhavcopy (effective 8 Jul 2024+)."""

from __future__ import annotations

from datetime import date

import pandas as pd

from stocksage.ingest.raw_store import (
    extract_single_csv_dataframe,
    finalize_bars_raw,
    sha256_bytes,
)

UDIFF_URL_TEMPLATE = (
    "https://nsearchives.nseindia.com/content/cm/"
    "BhavCopy_NSE_CM_0_0_0_{yyyymmdd}_F_0000.csv.zip"
)

UDIFF_REQUIRED_COLUMNS = {
    "TradDt",
    "TckrSymb",
    "SctySrs",
    "OpnPric",
    "HghPric",
    "LwPric",
    "ClsPric",
    "TtlTradgVol",
    "TtlTrfVal",
}


def udiff_bhavcopy_url(trade_date: date) -> str:
    return UDIFF_URL_TEMPLATE.format(yyyymmdd=trade_date.strftime("%Y%m%d"))


def parse_udiff_bhavcopy(
    payload: bytes,
    *,
    file_hash: str | None = None,
    allowed_series: tuple[str, ...] = ("EQ",),
    trade_date_override: date | None = None,
) -> pd.DataFrame:
    """Parse an NSE UDiFF CM bhavcopy CSV/ZIP into canonical ``bars_raw`` format."""
    digest = file_hash or sha256_bytes(payload)
    raw = extract_single_csv_dataframe(payload)
    missing = UDIFF_REQUIRED_COLUMNS - set(raw.columns)
    if missing:
        raise ValueError(f"Invalid UDiFF bhavcopy; missing columns: {sorted(missing)}")

    series_mask = raw["SctySrs"].isin(allowed_series) if allowed_series else pd.Series(True, index=raw.index)
    filtered = raw.loc[series_mask].copy()

    mapped = pd.DataFrame(
        {
            "symbol": filtered["TckrSymb"],
            "date": filtered["TradDt"],
            "open": filtered["OpnPric"],
            "high": filtered["HghPric"],
            "low": filtered["LwPric"],
            "close": filtered["ClsPric"],
            "prev_close": filtered["PrvsClsgPric"] if "PrvsClsgPric" in filtered.columns else float("nan"),
            "volume": filtered["TtlTradgVol"],
            "value": filtered["TtlTrfVal"],
            "series": filtered["SctySrs"],
            "isin": filtered["ISIN"] if "ISIN" in filtered.columns else "",
        }
    )
    return finalize_bars_raw(
        mapped,
        source="nse_udiff",
        file_hash=digest,
        trade_date_override=trade_date_override,
    )
