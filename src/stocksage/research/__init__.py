"""Research backtester, validation baselines, and statistical tests."""

from stocksage.research.backtest import BacktestResult, run_backtest
from stocksage.research.baselines import (
    RandomRankStudyResult,
    generate_synthetic_market,
    make_random_rank_override,
    run_index_200sma_timing,
    run_index_buy_and_hold,
    run_passive_momentum_hurdle,
    run_random_rank_study,
)
from stocksage.research.gates import (
    GateCriterion,
    GateEvaluation,
    evaluate_g1_research,
    evaluate_g2_paper,
    evaluate_g3_small_live,
    evaluate_kill_switches,
)
from stocksage.research.registry import append_trial, load_registry
from stocksage.research.stats import (
    PerformanceMetrics,
    compute_performance_metrics,
    deflated_sharpe_ratio,
    monthly_block_bootstrap,
    probability_of_backtest_overfitting,
)
from stocksage.research.walkforward import (
    DEFAULT_BASE_VARIANT,
    GridVariant,
    PlateauResult,
    WalkForwardFoldResult,
    WalkForwardSummary,
    apply_variant,
    build_parameter_grid,
    evaluate_parameter_plateau,
    run_walkforward,
)

__all__ = [
    "DEFAULT_BASE_VARIANT",
    "BacktestResult",
    "GateCriterion",
    "GateEvaluation",
    "GridVariant",
    "PerformanceMetrics",
    "PlateauResult",
    "RandomRankStudyResult",
    "WalkForwardFoldResult",
    "WalkForwardSummary",
    "append_trial",
    "apply_variant",
    "build_parameter_grid",
    "compute_performance_metrics",
    "deflated_sharpe_ratio",
    "evaluate_g1_research",
    "evaluate_g2_paper",
    "evaluate_g3_small_live",
    "evaluate_kill_switches",
    "evaluate_parameter_plateau",
    "generate_synthetic_market",
    "load_registry",
    "make_random_rank_override",
    "monthly_block_bootstrap",
    "probability_of_backtest_overfitting",
    "run_backtest",
    "run_index_200sma_timing",
    "run_index_buy_and_hold",
    "run_passive_momentum_hurdle",
    "run_random_rank_study",
    "run_walkforward",
]
