"""Validation checks and promotion gate evaluators G1–G4 + kill switches (§4.5, §4.6)."""

from __future__ import annotations

from dataclasses import dataclass

from stocksage.config import GatesConfig
from stocksage.research.stats import PerformanceMetrics


@dataclass(frozen=True, slots=True)
class GateCriterion:
    name: str
    passed: bool
    observed: str
    threshold: str


@dataclass(frozen=True, slots=True)
class GateEvaluation:
    gate: str
    passed: bool
    unlocks: str
    criteria: tuple[GateCriterion, ...]


def single_year_excess_concentration(
    strategy_metrics: PerformanceMetrics,
    benchmark_metrics: PerformanceMetrics,
) -> float:
    """Return max share of cumulative positive excess calendar-year points from any one year."""
    excess_by_yr = [
        strategy_metrics.calendar_year_returns_pct[yr] - benchmark_metrics.calendar_year_returns_pct[yr]
        for yr in strategy_metrics.calendar_year_returns_pct
        if yr in benchmark_metrics.calendar_year_returns_pct
    ]
    total_excess = sum(excess_by_yr)
    if total_excess <= 0 or not excess_by_yr:
        return 1.0
    return max(excess_by_yr) / total_excess


def evaluate_g1_research(
    *,
    cfg: GatesConfig,
    history_years: float,
    dev_val_metrics: PerformanceMetrics,
    dev_val_benchmark: PerformanceMetrics,
    holdout_metrics: PerformanceMetrics,
    holdout_benchmark: PerformanceMetrics,
    momentum_fund_metrics: PerformanceMetrics,
    full_cycle_metrics: PerformanceMetrics,
    stress_max_drawdown_pct: float,
    random_rank_percentile: float,
    plateau_neighbour_share: float,
    bootstrap_lower_excess_cagr: float,
    dsr_probability: float,
    pbo_value: float,
    costs_doubled_excess_cagr: float,
) -> GateEvaluation:
    """Evaluate all Gate G1 (Research -> Paper Trading) requirements from §4.5 and §4.6."""
    g1 = cfg.g1_research
    dev_excess = dev_val_metrics.cagr_pct - dev_val_benchmark.cagr_pct
    holdout_excess = holdout_metrics.cagr_pct - holdout_benchmark.cagr_pct
    vs_mom_fund = full_cycle_metrics.cagr_pct - momentum_fund_metrics.cagr_pct
    yr_share = single_year_excess_concentration(dev_val_metrics, dev_val_benchmark)

    criteria = (
        GateCriterion("history_years", history_years >= g1.min_history_years, f"{history_years:.1f}y", f">= {g1.min_history_years}y"),
        GateCriterion("dev_val_excess_cagr", dev_excess >= g1.min_excess_cagr_vs_benchmark_pct, f"{dev_excess:+.2f}%", f">= +{g1.min_excess_cagr_vs_benchmark_pct:.2f}%"),
        GateCriterion("holdout_excess_cagr", holdout_excess >= -g1.holdout_max_lag_vs_benchmark_pct, f"{holdout_excess:+.2f}%", f">= -{g1.holdout_max_lag_vs_benchmark_pct:.2f}%"),
        GateCriterion("vs_passive_momentum_fund", vs_mom_fund >= g1.min_excess_cagr_vs_momentum_fund_pct, f"{vs_mom_fund:+.2f}%", f">= +{g1.min_excess_cagr_vs_momentum_fund_pct:.2f}%"),
        GateCriterion("max_drawdown", full_cycle_metrics.max_drawdown_pct <= g1.max_drawdown_pct, f"{full_cycle_metrics.max_drawdown_pct:.2f}%", f"<= {g1.max_drawdown_pct:.2f}%"),
        GateCriterion("stress_drawdown", stress_max_drawdown_pct <= g1.stress_max_drawdown_pct, f"{stress_max_drawdown_pct:.2f}%", f"<= {g1.stress_max_drawdown_pct:.2f}%"),
        GateCriterion("random_rank_percentile", random_rank_percentile >= g1.random_rank_min_percentile, f"{random_rank_percentile:.1f}th", f">= {g1.random_rank_min_percentile:.1f}th"),
        GateCriterion("parameter_plateau", plateau_neighbour_share >= g1.plateau_min_neighbour_share, f"{plateau_neighbour_share:.1%}", f">= {g1.plateau_min_neighbour_share:.0%}"),
        GateCriterion("single_year_concentration", yr_share <= g1.max_single_year_excess_share, f"{yr_share:.1%}", f"<= {g1.max_single_year_excess_share:.0%}"),
        GateCriterion("block_bootstrap_90_lower", bootstrap_lower_excess_cagr > 0.0, f"{bootstrap_lower_excess_cagr:+.2f}%", "> 0.00%"),
        GateCriterion("deflated_sharpe", dsr_probability >= g1.min_deflated_sharpe_prob, f"{dsr_probability:.3f}", f">= {g1.min_deflated_sharpe_prob:.2f}"),
        GateCriterion("pbo", pbo_value <= g1.max_pbo, f"{pbo_value:.3f}", f"<= {g1.max_pbo:.2f}"),
        GateCriterion("cost_sensitivity_2x", costs_doubled_excess_cagr > 0.0, f"{costs_doubled_excess_cagr:+.2f}%", "> 0.00%"),
    )
    return GateEvaluation(
        gate="G1_RESEARCH",
        passed=all(c.passed for c in criteria),
        unlocks="Paper trading",
        criteria=criteria,
    )


def evaluate_g2_paper(
    *,
    cfg: GatesConfig,
    months_completed: int,
    rebalances_completed: int,
    failed_unclean_sessions: int,
    replay_position_mismatches: int,
    unexplained_sheet_diffs: int,
) -> GateEvaluation:
    g2 = cfg.g2_paper
    criteria = (
        GateCriterion("paper_months", months_completed >= g2.min_months, str(months_completed), f">= {g2.min_months}"),
        GateCriterion("paper_rebalances", rebalances_completed >= g2.min_rebalances, str(rebalances_completed), f">= {g2.min_rebalances}"),
        GateCriterion("fail_closed_discipline", failed_unclean_sessions == 0, str(failed_unclean_sessions), "0"),
        GateCriterion("replay_exact_match", replay_position_mismatches == 0, str(replay_position_mismatches), "0"),
        GateCriterion("sheet_diffs", unexplained_sheet_diffs == 0, str(unexplained_sheet_diffs), "0"),
    )
    return GateEvaluation("G2_PAPER", all(c.passed for c in criteria), "Small live money (25%)", criteria)


def evaluate_g3_small_live(
    *,
    cfg: GatesConfig,
    rebalances_completed: int,
    realised_to_model_cost_ratio: float,
    sheet_adherence_ratio: float,
    risk_rule_breaches: int,
) -> GateEvaluation:
    g3 = cfg.g3_small_live
    criteria = (
        GateCriterion("live_rebalances", rebalances_completed >= g3.min_rebalances, str(rebalances_completed), f">= {g3.min_rebalances}"),
        GateCriterion("cost_slippage_ratio", realised_to_model_cost_ratio <= g3.max_cost_slippage_multiple, f"{realised_to_model_cost_ratio:.2f}x", f"<= {g3.max_cost_slippage_multiple:.2f}x"),
        GateCriterion("sheet_adherence", sheet_adherence_ratio >= g3.min_sheet_adherence, f"{sheet_adherence_ratio:.1%}", f">= {g3.min_sheet_adherence:.0%}"),
        GateCriterion("risk_breaches", risk_rule_breaches == 0, str(risk_rule_breaches), "0"),
    )
    return GateEvaluation("G3_SMALL_LIVE", all(c.passed for c in criteria), "Scaling (50% -> 100%)", criteria)


def evaluate_kill_switches(
    *,
    cfg: GatesConfig,
    live_drawdown_pct: float,
    data_integrity_ok: bool,
    twelve_month_excess_pct: float,
) -> list[str]:
    """Return active live kill-switch/review alerts per Section 4.6."""
    alerts: list[str] = []
    if live_drawdown_pct >= cfg.kill_switches.live_drawdown_halt_pct:
        alerts.append(
            f"KILL_SWITCH_DRAWDOWN: Live drawdown {live_drawdown_pct:.2f}% >= {cfg.kill_switches.live_drawdown_halt_pct:.1f}% — stop new buys and review"
        )
    if not data_integrity_ok:
        alerts.append("KILL_SWITCH_DATA_INTEGRITY: Data gate failed — halt new entries and fix feed")
    if twelve_month_excess_pct <= -cfg.kill_switches.twelve_month_underperformance_review_pct:
        alerts.append(
            f"MANDATORY_12M_REVIEW: 12m excess {twelve_month_excess_pct:+.2f}% <= -{cfg.kill_switches.twelve_month_underperformance_review_pct:.1f}% — review without rule flip-flopping"
        )
    return alerts
