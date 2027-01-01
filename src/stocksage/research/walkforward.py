"""Pre-registered strategy parameter grid, plateau analysis, and walk-forward folds (§4.3–4.5)."""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from datetime import date
from typing import Literal

import numpy as np
import pandas as pd

from stocksage.config import ResolvedAppConfig
from stocksage.research.backtest import BacktestResult, run_backtest
from stocksage.research.stats import PerformanceMetrics, compute_performance_metrics


@dataclass(frozen=True, slots=True)
class GridVariant:
    lookback_mode: Literal["6m+12m", "12m_skip_21d"]
    n: int
    rebalance_frequency: Literal["monthly", "quarterly"]
    buffer_multiple: float
    overlay_mode: Literal["none", "trend_only", "trend_breadth"]
    catastrophic_stop_atr: float | None

    @property
    def label(self) -> str:
        stop_s = f"{self.catastrophic_stop_atr:g}atr" if self.catastrophic_stop_atr else "nostop"
        return (
            f"{self.lookback_mode}|n={self.n}|{self.rebalance_frequency}|"
            f"buf={self.buffer_multiple:g}|{self.overlay_mode}|{stop_s}"
        )


DEFAULT_BASE_VARIANT = GridVariant(
    lookback_mode="6m+12m",
    n=20,
    rebalance_frequency="monthly",
    buffer_multiple=2.0,
    overlay_mode="trend_breadth",
    catastrophic_stop_atr=None,
)


def build_parameter_grid() -> list[GridVariant]:
    """Generate the full 144-cell pre-registered parameter grid from Section 4.3."""
    variants: list[GridVariant] = []
    for lb, n_val, freq, buf, ov, stop in itertools.product(
        ("6m+12m", "12m_skip_21d"),
        (15, 20, 30),
        ("monthly", "quarterly"),
        (1.5, 2.0),
        ("none", "trend_only", "trend_breadth"),
        (None, 4.0),
    ):
        variants.append(
            GridVariant(
                lookback_mode=lb,
                n=n_val,
                rebalance_frequency=freq,
                buffer_multiple=buf,
                overlay_mode=ov,
                catastrophic_stop_atr=stop,
            )
        )
    return variants


def apply_variant(cfg: ResolvedAppConfig, variant: GridVariant) -> ResolvedAppConfig:
    """Return a validated copy of ``cfg`` patched with the parameters of ``variant``."""
    mom = cfg.strategy.strategy_momentum

    if variant.lookback_mode == "6m+12m":
        score_upd = mom.score.model_copy(
            update={"lookbacks_sessions": [126, 252], "weights": [0.5, 0.5], "skip_recent_sessions": 0}
        )
    else:
        score_upd = mom.score.model_copy(
            update={"lookbacks_sessions": [252], "weights": [1.0], "skip_recent_sessions": 21}
        )

    if variant.overlay_mode == "none":
        ov_upd = mom.overlay.model_copy(update={"enabled": False, "use_breadth": False})
    elif variant.overlay_mode == "trend_only":
        ov_upd = mom.overlay.model_copy(update={"enabled": True, "use_breadth": False})
    else:
        ov_upd = mom.overlay.model_copy(update={"enabled": True, "use_breadth": True})

    new_mom = mom.model_copy(
        update={
            "score": score_upd,
            "selection": mom.selection.model_copy(
                update={"n": variant.n, "buffer_multiple": variant.buffer_multiple}
            ),
            "overlay": ov_upd,
            "risk": mom.risk.model_copy(update={"catastrophic_stop_atr": variant.catastrophic_stop_atr}),
            "rebalance": mom.rebalance.model_copy(update={"frequency": variant.rebalance_frequency}),
        }
    )
    return cfg.model_copy(update={"strategy": cfg.strategy.model_copy(update={"strategy_momentum": new_mom})})


def _hamming_distance(a: GridVariant, b: GridVariant) -> int:
    fields = ("lookback_mode", "n", "rebalance_frequency", "buffer_multiple", "overlay_mode", "catastrophic_stop_atr")
    return sum(getattr(a, f) != getattr(b, f) for f in fields)


@dataclass(frozen=True, slots=True)
class PlateauResult:
    base_cagr_pct: float
    neighbour_count: int
    within_tolerance_count: int
    neighbour_share: float
    passed: bool


def evaluate_parameter_plateau(
    *,
    base_variant: GridVariant,
    cagr_by_variant: dict[GridVariant, float],
    tolerance_cagr_pct: float = 1.5,
    min_share: float = 0.70,
) -> PlateauResult:
    """Measure robustness across Hamming-distance-1 neighbours of ``base_variant`` (§4.5)."""
    if base_variant not in cagr_by_variant:
        raise KeyError(f"Base variant {base_variant.label} missing from grid results")
    base_cagr = cagr_by_variant[base_variant]
    neighbours = [v for v in cagr_by_variant if _hamming_distance(base_variant, v) == 1]
    if not neighbours:
        return PlateauResult(base_cagr, 0, 0, 0.0, False)
    within = sum(1 for v in neighbours if abs(cagr_by_variant[v] - base_cagr) <= tolerance_cagr_pct)
    share = within / len(neighbours)
    return PlateauResult(
        base_cagr_pct=base_cagr,
        neighbour_count=len(neighbours),
        within_tolerance_count=within,
        neighbour_share=share,
        passed=share >= min_share,
    )


@dataclass(frozen=True, slots=True)
class WalkForwardFoldResult:
    fold_name: str
    train_end: date
    test_start: date
    test_end: date
    chosen_variant: GridVariant
    test_result: BacktestResult


@dataclass(frozen=True, slots=True)
class WalkForwardSummary:
    folds: tuple[WalkForwardFoldResult, ...]
    stitched_nav: pd.DataFrame
    stitched_metrics: PerformanceMetrics


def run_walkforward(
    *,
    bars_raw: pd.DataFrame,
    corp_actions: pd.DataFrame,
    index_levels: pd.DataFrame,
    base_cfg: ResolvedAppConfig,
    folds: list[tuple[str, date, date, date, date]],
    candidate_variants: list[GridVariant],
    initial_capital: float = 1_000_000.0,
) -> WalkForwardSummary:
    """Run expanding/rolling walk-forward selection and stitch strictly out-of-sample NAV.

    Each tuple in ``folds`` is ``(fold_name, train_start, train_end, test_start, test_end)``.
    """
    fold_results: list[WalkForwardFoldResult] = []
    nav_segments: list[pd.DataFrame] = []
    cur_capital = initial_capital

    for fold_name, train_start, train_end, test_start, test_end in folds:
        best_variant: GridVariant | None = None
        best_score = -np.inf

        for variant in candidate_variants:
            v_cfg = apply_variant(base_cfg, variant)
            train_res = run_backtest(
                bars_raw=bars_raw,
                corp_actions=corp_actions,
                index_levels=index_levels,
                cfg=v_cfg,
                initial_capital=initial_capital,
                start_date=train_start,
                end_date=train_end,
                run_quality_checks=False,
            )
            # Rank by Calmar/Sharpe risk-adjusted composite rather than raw CAGR.
            score = train_res.metrics.sharpe + 0.25 * train_res.metrics.calmar
            if score > best_score:
                best_score = score
                best_variant = variant

        assert best_variant is not None
        chosen_cfg = apply_variant(base_cfg, best_variant)
        test_res = run_backtest(
            bars_raw=bars_raw,
            corp_actions=corp_actions,
            index_levels=index_levels,
            cfg=chosen_cfg,
            initial_capital=cur_capital,
            start_date=test_start,
            end_date=test_end,
            run_quality_checks=False,
        )
        fold_results.append(
            WalkForwardFoldResult(
                fold_name=fold_name,
                train_end=train_end,
                test_start=test_start,
                test_end=test_end,
                chosen_variant=best_variant,
                test_result=test_res,
            )
        )
        if not test_res.nav_daily.empty:
            nav_segments.append(test_res.nav_daily)
            cur_capital = float(test_res.nav_daily["nav"].iloc[-1])

    stitched = (
        pd.concat(nav_segments, ignore_index=True).drop_duplicates(subset=["date"], keep="last").sort_values("date")
        if nav_segments
        else pd.DataFrame(columns=["date", "nav", "cash", "exposure", "drawdown"])
    )
    return WalkForwardSummary(
        folds=tuple(fold_results),
        stitched_nav=stitched.reset_index(drop=True),
        stitched_metrics=compute_performance_metrics(stitched),
    )
