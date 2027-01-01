"""Second-source close cross-check comparator (§4.1, §6.3)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd


@dataclass(frozen=True, slots=True)
class CrossCheckMismatch:
    symbol: str
    trade_date: date
    primary_close: float
    secondary_close: float
    diff_pct: float
    secondary_source: str


def compare_second_source(
    primary_bars: pd.DataFrame,
    secondary_bars: pd.DataFrame,
    *,
    trade_date: date,
    max_diff_pct: float = 1.0,
) -> list[CrossCheckMismatch]:
    """Return every symbol whose primary vs second-source close diverges by > ``max_diff_pct``."""
    if primary_bars.empty or secondary_bars.empty:
        return []

    p = primary_bars.copy()
    p["date"] = pd.to_datetime(p["date"]).dt.date
    p = p.loc[p["date"] == trade_date, ["symbol", "close"]]

    s = secondary_bars.copy()
    s["date"] = pd.to_datetime(s["date"]).dt.date
    s = s.loc[s["date"] == trade_date, ["symbol", "close", "source"] if "source" in s.columns else ["symbol", "close"]]
    if "source" not in s.columns:
        s["source"] = "second_source"

    merged = p.merge(s, on="symbol", suffixes=("_primary", "_secondary"))
    mismatches: list[CrossCheckMismatch] = []
    for row in merged.itertuples(index=False):
        p_close = float(row.close_primary)
        s_close = float(row.close_secondary)
        if p_close <= 0 or s_close <= 0:
            diff_pct = 100.0
        else:
            diff_pct = abs(p_close - s_close) / p_close * 100.0
        if diff_pct > max_diff_pct:
            mismatches.append(
                CrossCheckMismatch(
                    symbol=str(row.symbol),
                    trade_date=trade_date,
                    primary_close=p_close,
                    secondary_close=s_close,
                    diff_pct=diff_pct,
                    secondary_source=str(row.source),
                )
            )
    return mismatches
