"""Index and Total Return Index (TRI) ingest & normalization."""

from __future__ import annotations

import io
import json
from datetime import date, timedelta

import httpx
import pandas as pd

from stocksage.ingest.raw_store import DEFAULT_NSE_HEADERS

NIFTY_INDICES_TRI_URL = "https://www.niftyindices.com/Backpage.aspx/getTotalReturnIndexString"
NSE_DAILY_INDICES_URL = "https://nsearchives.nseindia.com/content/indices/ind_close_all_{ddmmyyyy}.csv"

CANONICAL_NSE_INDEX_MAP = {
    "Nifty 50": "NIFTY_50",
    "Nifty 500": "NIFTY_500",
    "Nifty200 Momentum 30": "NIFTY200_MOMENTUM_30",
    "Nifty 200": "NIFTY_200",
}


def nse_daily_indices_url(trade_date: date) -> str:
    return NSE_DAILY_INDICES_URL.format(ddmmyyyy=trade_date.strftime("%d%m%Y"))


def parse_nse_daily_indices_csv(
    payload: bytes,
    *,
    index_map: dict[str, str] | None = None,
) -> pd.DataFrame:
    """Parse NSE's daily ``ind_close_all_DDMMYYYY.csv`` into ``index_levels`` rows."""
    df = pd.read_csv(io.BytesIO(payload))
    df.columns = [str(c).strip() for c in df.columns]
    mapping = index_map or CANONICAL_NSE_INDEX_MAP
    df["Index Name"] = df["Index Name"].astype(str).str.strip()
    filtered = df.loc[df["Index Name"].isin(mapping.keys())].copy()
    if filtered.empty:
        return pd.DataFrame(columns=["index", "date", "level", "is_total_return"])
    return pd.DataFrame(
        {
            "index": filtered["Index Name"].map(mapping),
            "date": pd.to_datetime(filtered["Index Date"], format="%d-%m-%Y").dt.date,
            "level": pd.to_numeric(filtered["Closing Index Value"], errors="coerce").astype("float64"),
            "is_total_return": False,
        }
    ).dropna(subset=["date", "level"]).reset_index(drop=True)


def parse_index_csv(
    payload: bytes,
    *,
    index_name: str,
    is_total_return: bool,
) -> pd.DataFrame:
    """Parse an NSE index or TRI CSV export into ``index_levels`` schema."""
    df = pd.read_csv(io.BytesIO(payload))
    df.columns = [str(c).strip() for c in df.columns]

    date_col = _pick_col(df.columns, ("Date", "HistoricalDate", "TIMESTAMP", "date"))
    level_col = _pick_col(
        df.columns,
        ("Total Returns Index", "Close", "CLOSE", "Index Value", "level", "Level"),
    )

    out = pd.DataFrame(
        {
            "index": index_name,
            "date": pd.to_datetime(df[date_col], format="mixed").dt.date,
            "level": pd.to_numeric(df[level_col], errors="coerce").astype("float64"),
            "is_total_return": bool(is_total_return),
        }
    )
    out = out.dropna(subset=["date", "level"]).sort_values("date").reset_index(drop=True)
    return out


def _pick_col(columns: pd.Index, candidates: tuple[str, ...]) -> str:
    lower_map = {str(c).lower(): str(c) for c in columns}
    for cand in candidates:
        match = lower_map.get(cand.lower())
        if match is not None:
            return match
    raise ValueError(f"Could not find any of {candidates} in index CSV columns: {list(columns)}")


def fetch_nifty_tri(
    *,
    api_index_name: str,
    canonical_name: str,
    start_date: date,
    end_date: date,
    timeout_seconds: float = 20.0,
) -> pd.DataFrame:
    """Fetch Total Return Index history from ``niftyindices.com`` in 360-day chunks."""
    headers = {
        **DEFAULT_NSE_HEADERS,
        "Content-Type": "application/json; charset=UTF-8",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": "https://www.niftyindices.com/reports/historical-data",
    }
    frames: list[pd.DataFrame] = []
    with httpx.Client(headers=headers, timeout=timeout_seconds, follow_redirects=True) as client:
        client.get("https://www.niftyindices.com/reports/historical-data")
        cur_start = start_date
        while cur_start <= end_date:
            cur_end = min(end_date, cur_start + timedelta(days=360))
            cinfo = (
                f"{{'name':'{api_index_name}','startDate':'{cur_start.strftime('%d-%b-%Y')}',"
                f"'endDate':'{cur_end.strftime('%d-%b-%Y')}','indexName':'{api_index_name}'}}"
            )
            resp = client.post(NIFTY_INDICES_TRI_URL, json={"cinfo": cinfo})
            resp.raise_for_status()
            if not resp.text.lstrip().startswith("{"):
                raise RuntimeError(
                    "niftyindices.com blocked automated TRI fetch (non-JSON WAF response); "
                    "place exported TRI CSV into data/manual_drop/ or use NSE daily index archive."
                )
            payload = resp.json().get("d", "")
            records = json.loads(payload) if isinstance(payload, str) and payload else payload
            if isinstance(records, list) and records:
                chunk_df = pd.DataFrame(records)
                date_col = _pick_col(chunk_df.columns, ("Date", "HistoricalDate", "date"))
                level_col = _pick_col(
                    chunk_df.columns,
                    ("TotalReturnsIndex", "Total Returns Index", "Close", "level"),
                )
                frames.append(
                    pd.DataFrame(
                        {
                            "index": canonical_name,
                            "date": pd.to_datetime(chunk_df[date_col], format="mixed").dt.date,
                            "level": pd.to_numeric(chunk_df[level_col], errors="coerce").astype("float64"),
                            "is_total_return": True,
                        }
                    )
                )
            cur_start = cur_end + timedelta(days=1)

    if not frames:
        return pd.DataFrame(columns=["index", "date", "level", "is_total_return"])
    combined = pd.concat(frames, ignore_index=True).dropna(subset=["date", "level"])
    return combined.drop_duplicates(subset=["index", "date"]).sort_values("date").reset_index(drop=True)
