"""Market-trend and breadth exposure overlay (§3.4)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

from stocksage.config import OverlayStrategyConfig


@dataclass(frozen=True, slots=True)
class RegimeSnapshot:
    date: date
    trend_state: str
    breadth: float
    exposure_E: float
    crash_guard: bool
    index_level: float
    index_sma200: float


def compute_regime(
    *,
    trade_date: date,
    index_levels: pd.DataFrame,
    above_sma200_count: int,
    eligible_pool_count: int,
    cfg: OverlayStrategyConfig,
    prior_trend_state: str = "ON",
    crash_guard_until_date: date | None = None,
) -> tuple[RegimeSnapshot, date | None]:
    """Compute market trend state, pool breadth, and exposure budget E in {0.0, 0.5, 1.0}."""
    idx = index_levels.copy()
    if not idx.empty and not isinstance(idx["date"].iloc[0], date):
        idx["date"] = pd.to_datetime(idx["date"]).dt.date
    series = (
        idx.loc[(idx["index"] == cfg.trend_index) & (idx["date"] <= trade_date)]
        .sort_values("date")
    )
    if series.empty:
        raise ValueError(f"No index data for {cfg.trend_index} up to {trade_date}")

    levels = series["level"].to_numpy(dtype=np.float64)
    curr_level = float(levels[-1])
    sma_window = min(len(levels), cfg.trend_sma_sessions)
    sma200 = float(np.mean(levels[-sma_window:]))

    band = cfg.trend_band_pct / 100.0
    if len(levels) < cfg.trend_sma_sessions:
        # Insufficient warmup: keep prior trend state conservatively.
        trend_state = prior_trend_state
    elif curr_level > (1.0 + band) * sma200:
        trend_state = "ON"
    elif curr_level < (1.0 - band) * sma200:
        trend_state = "OFF"
    else:
        trend_state = prior_trend_state

    breadth = (above_sma200_count / eligible_pool_count * 100.0) if eligible_pool_count > 0 else 0.0
    if not cfg.enabled:
        exposure_e = 1.0
    elif not cfg.use_breadth:
        exposure_e = 1.0 if trend_state == "ON" else 0.0
    else:
        trend_ok = trend_state == "ON"
        breadth_ok = breadth >= cfg.breadth_min_pct
        if trend_ok and breadth_ok:
            exposure_e = 1.0
        elif trend_ok or breadth_ok:
            exposure_e = 0.5
        else:
            exposure_e = 0.0

    # Optional crash guard (§3.4): if Nifty 500 was >15% below 252d high, cap E at 50%
    # until 3 calendar months after trend turns ON.
    crash_active = False
    next_until = crash_guard_until_date
    if cfg.crash_guard:
        high_252 = float(np.max(levels[-min(len(levels), 252) :]))
        if high_252 > 0 and curr_level < 0.85 * high_252:
            crash_active = True
            next_until = trade_date + timedelta(days=90)
        elif prior_trend_state != "ON" and trend_state == "ON" and next_until is not None:
            next_until = max(next_until, trade_date + timedelta(days=90))

        if next_until is not None and trade_date <= next_until:
            crash_active = True
            exposure_e = min(exposure_e, 0.5)
        elif next_until is not None and trade_date > next_until:
            next_until = None

    snap = RegimeSnapshot(
        date=trade_date,
        trend_state=trend_state,
        breadth=breadth,
        exposure_E=exposure_e,
        crash_guard=crash_active,
        index_level=curr_level,
        index_sma200=sma200,
    )
    return snap, next_until
