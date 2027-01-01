"""Drift monitor: realised vs modelled execution costs and live NAV vs shadow backtest (§4.7)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True, slots=True)
class CostDriftReport:
    matched_fills: int
    realised_total_charges: float
    modelled_total_charges: float
    cost_multiple: float
    avg_price_slippage_bps: float
    within_g3_limit: bool


@dataclass(frozen=True, slots=True)
class NavDriftReport:
    overlapping_sessions: int
    live_total_return_pct: float
    shadow_total_return_pct: float
    tracking_diff_pct: float
    max_abs_daily_diff_pct: float
    return_correlation: float


def compute_cost_drift(
    *,
    realised_fills: pd.DataFrame,
    modelled_fills: pd.DataFrame,
    max_multiple: float = 1.5,
) -> CostDriftReport:
    """Compare realised contract-note charges & fill prices against modelled executions."""
    if realised_fills.empty or modelled_fills.empty:
        return CostDriftReport(0, 0.0, 0.0, 1.0, 0.0, True)

    r = realised_fills.copy()
    m = modelled_fills.copy()
    r["date"] = pd.to_datetime(r["date"]).dt.date
    m["date"] = pd.to_datetime(m["date"]).dt.date

    merged = r.merge(m, on=["date", "symbol", "side"], suffixes=("_real", "_model"))
    if merged.empty:
        return CostDriftReport(0, 0.0, 0.0, 1.0, 0.0, True)

    real_chg = float(merged["charges_real"].sum())
    mod_chg = float(merged["charges_model"].sum())
    cost_mult = (real_chg / mod_chg) if mod_chg > 1e-9 else 1.0

    # Signed execution slippage in bps relative to modelled fill price (positive = worse fill)
    bps_list: list[float] = []
    for row in merged.itertuples(index=False):
        mp = float(row.price_model)
        rp = float(row.price_real)
        if mp > 0:
            sign = 1.0 if str(row.side) == "BUY" else -1.0
            bps_list.append(sign * (rp / mp - 1.0) * 10_000.0)
    avg_bps = float(np.mean(bps_list)) if bps_list else 0.0

    return CostDriftReport(
        matched_fills=len(merged),
        realised_total_charges=real_chg,
        modelled_total_charges=mod_chg,
        cost_multiple=cost_mult,
        avg_price_slippage_bps=avg_bps,
        within_g3_limit=cost_mult <= max_multiple,
    )


def compute_nav_drift(
    *,
    live_nav: pd.DataFrame,
    shadow_nav: pd.DataFrame,
) -> NavDriftReport:
    """Compare live/paper NAV series against shadow backtest run on the same trading days."""
    if live_nav.empty or shadow_nav.empty:
        return NavDriftReport(0, 0.0, 0.0, 0.0, 0.0, 1.0)

    lv = live_nav[["date", "nav"]].copy()
    sh = shadow_nav[["date", "nav"]].copy()
    lv["date"] = pd.to_datetime(lv["date"]).dt.date
    sh["date"] = pd.to_datetime(sh["date"]).dt.date

    merged = lv.merge(sh, on="date", suffixes=("_live", "_shadow")).sort_values("date")
    if len(merged) < 2:
        return NavDriftReport(len(merged), 0.0, 0.0, 0.0, 0.0, 1.0)

    lnav = merged["nav_live"].to_numpy(dtype=np.float64)
    snav = merged["nav_shadow"].to_numpy(dtype=np.float64)
    live_ret = (lnav[-1] / lnav[0] - 1.0) * 100.0
    shad_ret = (snav[-1] / snav[0] - 1.0) * 100.0

    l_daily = lnav[1:] / lnav[:-1] - 1.0
    s_daily = snav[1:] / snav[:-1] - 1.0
    max_gap = float(np.max(np.abs(l_daily - s_daily)) * 100.0) if len(l_daily) else 0.0
    corr = float(np.corrcoef(l_daily, s_daily)[0, 1]) if len(l_daily) > 1 and np.std(l_daily) > 0 and np.std(s_daily) > 0 else 1.0

    return NavDriftReport(
        overlapping_sessions=len(merged),
        live_total_return_pct=live_ret,
        shadow_total_return_pct=shad_ret,
        tracking_diff_pct=live_ret - shad_ret,
        max_abs_daily_diff_pct=max_gap,
        return_correlation=corr,
    )
