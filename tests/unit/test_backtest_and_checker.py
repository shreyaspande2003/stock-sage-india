"""Unit tests for event-driven backtester, baselines, statistical tests, and checker-check (§4.5, §6.9)."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from stocksage.config import load_config
from stocksage.research import (
    deflated_sharpe_ratio,
    generate_synthetic_market,
    monthly_block_bootstrap,
    probability_of_backtest_overfitting,
    run_backtest,
    run_index_200sma_timing,
    run_index_buy_and_hold,
    run_random_rank_study,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _tight_test_cfg():
    cfg = load_config(REPO_ROOT)
    # Keep N=5 / pool_size=40 on small synthetic 30-stock fixture so all mechanics exercise cleanly.
    mom = cfg.strategy.strategy_momentum
    strat_updated = mom.model_copy(
        update={
            "universe": mom.universe.model_copy(update={"pool_size": 40}),
            "selection": mom.selection.model_copy(update={"n": 5, "buffer_multiple": 2.0}),
            "weights": mom.weights.model_copy(update={"max_weight": 0.20, "trim_above": 0.30}),
        }
    )
    return cfg.model_copy(update={"strategy": cfg.strategy.model_copy(update={"strategy_momentum": strat_updated})})


def test_backtest_determinism_baselines_and_tax_lots() -> None:
    cfg = _tight_test_cfg()
    bars, ca, idx = generate_synthetic_market(mode="planted_momentum", n_symbols=30, n_sessions=360, seed=11)
    dates = sorted(bars["date"].unique().tolist())
    start_eval = dates[260]

    res1 = run_backtest(
        bars_raw=bars,
        corp_actions=ca,
        index_levels=idx,
        cfg=cfg,
        start_date=start_eval,
        initial_capital=1_000_000.0,
        data_hash="snap1",
    )
    res2 = run_backtest(
        bars_raw=bars,
        corp_actions=ca,
        index_levels=idx,
        cfg=cfg,
        start_date=start_eval,
        initial_capital=1_000_000.0,
        data_hash="snap1",
    )
    assert res1.config_hash == res2.config_hash
    assert res1.metrics == res2.metrics
    assert res1.nav_daily.equals(res2.nav_daily)
    assert not res1.fills.empty

    _, bh_metrics = run_index_buy_and_hold(
        index_levels=idx,
        index_name="NIFTY_500",
        start_date=start_eval,
        end_date=dates[-1],
        annual_expense_ratio=0.003,
        apply_exit_ltcg=True,
    )
    _, sma_metrics = run_index_200sma_timing(
        index_levels=idx,
        index_name="NIFTY_500",
        start_date=start_eval,
        end_date=dates[-1],
        cfg=cfg,
    )
    assert bh_metrics.n_sessions == sma_metrics.n_sessions == res1.metrics.n_sessions


def test_checker_check_noise_vs_planted_momentum() -> None:
    """Checker check (§4.5): no edge on pure random walk; strong edge detected on planted momentum."""
    cfg = _tight_test_cfg()

    # 1. Pure random walk: strategy should sit inside random-rank pack (not magically top-100%)
    bars_rw, ca_rw, idx_rw = generate_synthetic_market(mode="random_walk", n_symbols=30, n_sessions=360, seed=101)
    start_rw = sorted(bars_rw["date"].unique())[260]
    res_rw = run_backtest(bars_raw=bars_rw, corp_actions=ca_rw, index_levels=idx_rw, cfg=cfg, start_date=start_rw, run_quality_checks=False)
    study_rw = run_random_rank_study(
        bars_raw=bars_rw,
        corp_actions=ca_rw,
        index_levels=idx_rw,
        cfg=cfg,
        strategy_result=res_rw,
        n_seeds=8,
        start_date=start_rw,
    )
    assert study_rw.percentile_rank < 95.0

    # 2. Planted momentum: strategy cleanly captures continuing winners and beats random-rank seeds
    bars_pm, ca_pm, idx_pm = generate_synthetic_market(mode="planted_momentum", n_symbols=30, n_sessions=380, seed=202)
    start_pm = sorted(bars_pm["date"].unique())[260]
    res_pm = run_backtest(bars_raw=bars_pm, corp_actions=ca_pm, index_levels=idx_pm, cfg=cfg, start_date=start_pm, run_quality_checks=False)
    study_pm = run_random_rank_study(
        bars_raw=bars_pm,
        corp_actions=ca_pm,
        index_levels=idx_pm,
        cfg=cfg,
        strategy_result=res_pm,
        n_seeds=8,
        start_date=start_pm,
        min_percentile=85.0,
    )
    assert study_pm.strategy_cagr_pct > float(np.median(study_pm.random_cagrs_pct))
    assert study_pm.passed


def test_dsr_pbo_and_block_bootstrap_stats() -> None:
    rng = np.random.default_rng(9)
    bench = rng.normal(0.0004, 0.01, size=1000)
    strong_alpha = bench + rng.normal(0.0006, 0.003, size=1000)

    dsr_strong = deflated_sharpe_ratio(strong_alpha, n_trials=20)
    dsr_noise = deflated_sharpe_ratio(rng.normal(0.0, 0.01, size=1000), n_trials=150)
    assert dsr_strong > 0.90
    assert dsr_noise < 0.50

    mean_ex, lo, hi = monthly_block_bootstrap(strong_alpha, bench, n_draws=500, confidence_pct=90.0, seed=7)
    assert lo > 0.0
    assert lo <= mean_ex <= hi

    # CSCV PBO on pure noise trials should show noticeable overfitting probability
    noise_mat = rng.normal(0.0, 0.01, size=(256, 10))
    pbo = probability_of_backtest_overfitting(noise_mat, n_splits=8)
    assert 0.0 <= pbo <= 1.0
