"""Unit tests for Phase 2 walk-forward folds, plateau analysis, promotion gates, and trial registry."""

from __future__ import annotations

import shutil
from pathlib import Path

from stocksage.config import load_config
from stocksage.research import (
    DEFAULT_BASE_VARIANT,
    PerformanceMetrics,
    append_trial,
    apply_variant,
    build_parameter_grid,
    evaluate_g1_research,
    evaluate_g2_paper,
    evaluate_g3_small_live,
    evaluate_kill_switches,
    evaluate_parameter_plateau,
    generate_synthetic_market,
    load_registry,
    run_walkforward,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_parameter_grid_plateau_and_walkforward() -> None:
    grid = build_parameter_grid()
    assert len(grid) == 144
    assert DEFAULT_BASE_VARIANT in grid

    cfg = load_config(REPO_ROOT)
    # Apply 12m_skip_21d + trend_only variant cleanly
    v_alt = grid[-1]
    patched = apply_variant(cfg, v_alt)
    assert patched.strategy.strategy_momentum.score.skip_recent_sessions == 21
    assert patched.strategy.strategy_momentum.risk.catastrophic_stop_atr == 4.0

    # Parameter plateau evaluation
    fake_cagrs = {v: 18.0 for v in grid}
    plateau_pass = evaluate_parameter_plateau(base_variant=DEFAULT_BASE_VARIANT, cagr_by_variant=fake_cagrs)
    assert plateau_pass.passed
    assert plateau_pass.neighbour_share == 1.0

    # Shrink grid subset to run 2 rolling walk-forward folds quickly
    bars, ca, idx = generate_synthetic_market(mode="planted_momentum", n_symbols=20, n_sessions=320, seed=77)
    dates = sorted(bars["date"].unique().tolist())
    mom = cfg.strategy.strategy_momentum
    tight_cfg = cfg.model_copy(
        update={
            "strategy": cfg.strategy.model_copy(
                update={
                    "strategy_momentum": mom.model_copy(
                        update={
                            "universe": mom.universe.model_copy(update={"pool_size": 25}),
                            "selection": mom.selection.model_copy(update={"n": 5, "buffer_multiple": 2.0}),
                            "weights": mom.weights.model_copy(update={"max_weight": 0.20, "trim_above": 0.30}),
                        }
                    )
                }
            )
        }
    )
    small_variants = [
        DEFAULT_BASE_VARIANT.lookback_mode and DEFAULT_BASE_VARIANT,
    ]
    from stocksage.research import GridVariant

    small_variants = [
        GridVariant("6m+12m", 5, "monthly", 2.0, "trend_breadth", None),
        GridVariant("12m_skip_21d", 5, "monthly", 2.0, "trend_only", None),
    ]
    wf = run_walkforward(
        bars_raw=bars,
        corp_actions=ca,
        index_levels=idx,
        base_cfg=tight_cfg,
        folds=[
            ("fold1", dates[258], dates[285], dates[286], dates[302]),
            ("fold2", dates[258], dates[302], dates[303], dates[319]),
        ],
        candidate_variants=small_variants,
    )
    assert len(wf.folds) == 2
    assert not wf.stitched_nav.empty


def test_promotion_gates_g1_g2_g3_and_kill_switches() -> None:
    gates_cfg = load_config(REPO_ROOT).gates
    bench_yr = {2015 + y: 12.0 for y in range(10)}
    strat_yr = {2015 + y: 16.0 for y in range(10)}  # +4 pp steady across 10 years -> 10% per year concentration

    dev_m = PerformanceMetrics(16.0, 15.0, 1.0, 1.4, 22.0, 0.72, 120.0, 300.0, 2500, strat_yr)
    bench_m = PerformanceMetrics(12.0, 16.0, 0.75, 1.0, 35.0, 0.34, 0.0, 200.0, 2500, bench_yr)
    hold_m = PerformanceMetrics(11.5, 14.0, 0.8, 1.1, 18.0, 0.64, 110.0, 25.0, 500, {2024: 11.5})
    hold_b = PerformanceMetrics(11.0, 15.0, 0.7, 0.9, 20.0, 0.55, 0.0, 23.0, 500, {2024: 11.0})
    mom_hurdle = PerformanceMetrics(14.5, 18.0, 0.8, 1.1, 32.0, 0.45, 0.0, 250.0, 2500, {})

    g1_pass = evaluate_g1_research(
        cfg=gates_cfg,
        history_years=17.0,
        dev_val_metrics=dev_m,
        dev_val_benchmark=bench_m,
        holdout_metrics=hold_m,
        holdout_benchmark=hold_b,
        momentum_fund_metrics=mom_hurdle,
        full_cycle_metrics=dev_m,
        stress_max_drawdown_pct=28.0,
        random_rank_percentile=97.0,
        plateau_neighbour_share=0.80,
        bootstrap_lower_excess_cagr=1.2,
        dsr_probability=0.95,
        pbo_value=0.18,
        costs_doubled_excess_cagr=2.1,
    )
    assert g1_pass.passed

    g1_fail = evaluate_g1_research(
        cfg=gates_cfg,
        history_years=10.0,  # Fails min 15y
        dev_val_metrics=dev_m,
        dev_val_benchmark=bench_m,
        holdout_metrics=hold_m,
        holdout_benchmark=hold_b,
        momentum_fund_metrics=mom_hurdle,
        full_cycle_metrics=dev_m,
        stress_max_drawdown_pct=45.0,  # Fails stress 40%
        random_rank_percentile=80.0,   # Fails 95th
        plateau_neighbour_share=0.80,
        bootstrap_lower_excess_cagr=-0.5,  # Fails > 0
        dsr_probability=0.70,          # Fails 0.90
        pbo_value=0.45,                # Fails 0.30
        costs_doubled_excess_cagr=1.0,
    )
    assert not g1_fail.passed

    assert evaluate_g2_paper(
        cfg=gates_cfg,
        months_completed=6,
        rebalances_completed=6,
        failed_unclean_sessions=0,
        replay_position_mismatches=0,
        unexplained_sheet_diffs=0,
    ).passed
    assert evaluate_g3_small_live(
        cfg=gates_cfg,
        rebalances_completed=3,
        realised_to_model_cost_ratio=1.2,
        sheet_adherence_ratio=0.98,
        risk_rule_breaches=0,
    ).passed

    alerts = evaluate_kill_switches(
        cfg=gates_cfg,
        live_drawdown_pct=16.0,
        data_integrity_ok=False,
        twelve_month_excess_pct=-12.0,
    )
    assert len(alerts) == 3


def test_registry_append_persists_trials(tmp_path: Path) -> None:
    reg_file = tmp_path / "registry.yaml"
    shutil.copy2(REPO_ROOT / "research" / "registry.yaml", reg_file)
    count1 = append_trial(
        reg_file,
        run_id="trial-001",
        hypothesis_id="H1",
        split="dev",
        variant_label=DEFAULT_BASE_VARIANT.label,
        config_hash="cfg123",
        data_hash="data456",
        git_commit="abc1234",
        metrics={"cagr_pct": 18.2, "max_dd": 24.5},
        gate_passed=False,
        notes="synthetic smoke trial",
    )
    assert count1 == 1
    loaded = load_registry(reg_file)
    assert len(loaded["pre_registered_hypotheses"]) == 4
    assert loaded["trials"][0]["run_id"] == "trial-001"
