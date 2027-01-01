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
from stocksage.research.stats import (
    PerformanceMetrics,
    compute_performance_metrics,
    deflated_sharpe_ratio,
    monthly_block_bootstrap,
    probability_of_backtest_overfitting,
)

__all__ = [
    "BacktestResult",
    "PerformanceMetrics",
    "RandomRankStudyResult",
    "compute_performance_metrics",
    "deflated_sharpe_ratio",
    "generate_synthetic_market",
    "make_random_rank_override",
    "monthly_block_bootstrap",
    "probability_of_backtest_overfitting",
    "run_backtest",
    "run_index_200sma_timing",
    "run_index_buy_and_hold",
    "run_passive_momentum_hurdle",
    "run_random_rank_study",
]
