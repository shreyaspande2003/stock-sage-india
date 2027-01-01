"""Portfolio risk state tracking: drawdown ladder, kill switch, monthly freeze, ATR stops (§3.6)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from stocksage.config import RiskStrategyConfig


@dataclass
class RiskState:
    peak_nav: float
    kill_switch_active: bool = False
    trend_on_streak: int = 0
    current_ym: tuple[int, int] | None = None
    month_start_nav: float = 0.0
    monthly_freeze_active: bool = False
    highest_close_since_entry: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RiskEvaluation:
    effective_exposure: float
    drawdown_pct: float
    monthly_return_pct: float
    monthly_buy_frozen: bool
    kill_switch_active: bool
    stop_triggered_symbols: frozenset[str]


def evaluate_risk(
    *,
    trade_date: date,
    nav: float,
    base_exposure_e: float,
    trend_state: str,
    held_symbols: set[str],
    close_map: dict[str, float],
    atr14_map: dict[str, float],
    state: RiskState,
    cfg: RiskStrategyConfig,
) -> RiskEvaluation:
    """Update peak NAV, monthly loss freeze, drawdown ladder, and catastrophic ATR stops."""
    state.peak_nav = max(state.peak_nav, nav)
    dd_pct = ((state.peak_nav - nav) / state.peak_nav * 100.0) if state.peak_nav > 0 else 0.0

    ym = (trade_date.year, trade_date.month)
    if state.current_ym != ym:
        state.current_ym = ym
        state.month_start_nav = nav
        state.monthly_freeze_active = False

    monthly_ret_pct = ((nav / state.month_start_nav) - 1.0) * 100.0 if state.month_start_nav > 0 else 0.0
    if monthly_ret_pct <= -cfg.monthly_loss_freeze_pct:
        state.monthly_freeze_active = True

    if trend_state == "ON":
        state.trend_on_streak += 1
    else:
        state.trend_on_streak = 0

    # Sort ladder thresholds descending so deepest breach wins.
    sorted_ladder = sorted(cfg.dd_ladder, key=lambda pair: pair[0], reverse=True)
    dd_mult = 1.0
    for thresh_pct, mult in sorted_ladder:
        if dd_pct >= thresh_pct:
            dd_mult = mult
            if mult == 0.0:
                state.kill_switch_active = True
            break

    # Kill-switch resumes only when trend is ON for resume_after_sessions consecutive days.
    if state.kill_switch_active:
        if trend_state == "ON" and state.trend_on_streak >= cfg.resume_after_sessions and dd_pct < max(t for t, _ in cfg.dd_ladder):
            state.kill_switch_active = False
        else:
            dd_mult = 0.0

    effective_e = base_exposure_e * dd_mult

    # Maintain trailing highest close since entry and check catastrophic stop (optional candidate).
    for sym in list(state.highest_close_since_entry):
        if sym not in held_symbols:
            del state.highest_close_since_entry[sym]
    stop_hits: set[str] = set()
    for sym in held_symbols:
        px = close_map.get(sym)
        if px is None or px <= 0:
            continue
        prev_hi = state.highest_close_since_entry.get(sym, px)
        hi = max(prev_hi, px)
        state.highest_close_since_entry[sym] = hi
        if cfg.catastrophic_stop_atr is not None:
            atr = atr14_map.get(sym)
            if atr is not None and atr > 0 and px < hi - cfg.catastrophic_stop_atr * atr:
                stop_hits.add(sym)

    return RiskEvaluation(
        effective_exposure=effective_e,
        drawdown_pct=dd_pct,
        monthly_return_pct=monthly_ret_pct,
        monthly_buy_frozen=state.monthly_freeze_active,
        kill_switch_active=state.kill_switch_active,
        stop_triggered_symbols=frozenset(stop_hits),
    )
