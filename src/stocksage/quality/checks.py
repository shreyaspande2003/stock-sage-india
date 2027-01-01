"""Fail-closed data quality gate: freshness, coverage, jump guard, OHLC/volume sanity, cross-check."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from stocksage.config import QualityConfig
from stocksage.ingest.corp_actions import jump_reconciled_by_action
from stocksage.ingest.crosscheck import compare_second_source


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    passed: bool
    message: str
    flagged_symbols: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class QualityReport:
    trade_date: date
    passed: bool
    exits_only: bool
    checks: tuple[CheckResult, ...]
    flagged_by_check: dict[str, tuple[str, ...]] = field(default_factory=dict)


def run_quality_gate(
    *,
    trade_date: date,
    bars_raw: pd.DataFrame,
    corp_actions: pd.DataFrame,
    index_levels: pd.DataFrame,
    prior_universe_symbols: set[str] | list[str] | tuple[str, ...],
    cfg: QualityConfig,
    second_source: pd.DataFrame | None = None,
) -> QualityReport:
    """Evaluate all data-integrity invariants for ``trade_date``.

    Fail-closed rule (§6.3–6.4): any failed check sets ``passed=False`` and
    ``exits_only=True``, blocking new buys while allowing scheduled exits.
    """
    bars = bars_raw.copy()
    if not bars.empty:
        bars["date"] = pd.to_datetime(bars["date"]).dt.date
    # Strictly causal filter: inspect only bars up to and including ``trade_date``.
    causal_bars = bars.loc[bars["date"] <= trade_date].copy() if not bars.empty else bars
    today_bars = causal_bars.loc[causal_bars["date"] == trade_date].copy() if not causal_bars.empty else causal_bars

    checks = [
        _check_bars_freshness(today_bars, causal_bars, trade_date, cfg.max_staleness_days),
        _check_index_freshness(index_levels, trade_date, cfg.benchmark_index),
        _check_universe_coverage(today_bars, set(prior_universe_symbols), cfg.min_universe_coverage),
        _check_ohlc_volume_sanity(today_bars, cfg.min_positive_volume_share),
        _check_jump_guard(today_bars, causal_bars, corp_actions, trade_date, cfg.jump_guard_pct),
        _check_second_source(today_bars, second_source, trade_date, cfg.crosscheck_max_diff_pct),
    ]

    passed = all(c.passed for c in checks)
    flagged = {c.name: c.flagged_symbols for c in checks if c.flagged_symbols}
    return QualityReport(
        trade_date=trade_date,
        passed=passed,
        exits_only=not passed,
        checks=tuple(checks),
        flagged_by_check=flagged,
    )


def _check_bars_freshness(
    today_bars: pd.DataFrame,
    causal_bars: pd.DataFrame,
    trade_date: date,
    max_staleness_days: int,
) -> CheckResult:
    if causal_bars.empty:
        return CheckResult("freshness_bars", False, "No equity bars present in data lake")
    if today_bars.empty:
        latest = max(causal_bars["date"])
        lag_days = (trade_date - latest).days
        return CheckResult(
            "freshness_bars",
            False,
            f"Missing equity bars for {trade_date} (latest={latest}, lag={lag_days}d, max={max_staleness_days}d)",
        )
    return CheckResult("freshness_bars", True, f"{len(today_bars)} rows present on {trade_date}")


def _check_index_freshness(
    index_levels: pd.DataFrame,
    trade_date: date,
    benchmark_index: str,
) -> CheckResult:
    if index_levels.empty:
        return CheckResult("freshness_index", False, f"No index levels available for {benchmark_index}")
    idx = index_levels.copy()
    idx["date"] = pd.to_datetime(idx["date"]).dt.date
    present = idx.loc[(idx["index"] == benchmark_index) & (idx["date"] == trade_date)]
    if present.empty or not np.isfinite(present["level"].iloc[0]) or float(present["level"].iloc[0]) <= 0:
        return CheckResult("freshness_index", False, f"{benchmark_index} missing or invalid on {trade_date}")
    return CheckResult("freshness_index", True, f"{benchmark_index} valid on {trade_date}")


def _check_universe_coverage(
    today_bars: pd.DataFrame,
    prior_universe: set[str],
    min_coverage: float,
) -> CheckResult:
    if not prior_universe:
        return CheckResult("universe_coverage", True, "No prior universe baseline supplied")
    present_syms = set(today_bars["symbol"].astype(str)) if not today_bars.empty else set()
    missing = sorted(prior_universe - present_syms)
    coverage = (len(prior_universe) - len(missing)) / len(prior_universe)
    if coverage < min_coverage:
        return CheckResult(
            "universe_coverage",
            False,
            f"Coverage {coverage:.2%} below minimum {min_coverage:.2%} ({len(missing)} missing)",
            flagged_symbols=tuple(missing),
        )
    return CheckResult(
        "universe_coverage",
        True,
        f"Coverage {coverage:.2%} ({len(prior_universe) - len(missing)}/{len(prior_universe)})",
    )


def _check_ohlc_volume_sanity(
    today_bars: pd.DataFrame,
    min_positive_volume_share: float,
) -> CheckResult:
    if today_bars.empty:
        return CheckResult("ohlc_volume_sanity", False, "No bars to validate")

    o = today_bars["open"].to_numpy(dtype=np.float64)
    h = today_bars["high"].to_numpy(dtype=np.float64)
    lo = today_bars["low"].to_numpy(dtype=np.float64)
    c = today_bars["close"].to_numpy(dtype=np.float64)
    v = today_bars["volume"].to_numpy(dtype=np.float64)

    bad_mask = (
        ~np.isfinite(o)
        | ~np.isfinite(h)
        | ~np.isfinite(lo)
        | ~np.isfinite(c)
        | ~np.isfinite(v)
        | (o <= 0)
        | (h <= 0)
        | (lo <= 0)
        | (c <= 0)
        | (v < 0)
        | (h < lo)
        | (o < lo)
        | (o > h)
        | (c < lo)
        | (c > h)
    )
    if bad_mask.any():
        bad_syms = tuple(sorted(today_bars.loc[bad_mask, "symbol"].astype(str).tolist()))
        return CheckResult(
            "ohlc_volume_sanity",
            False,
            f"Invalid OHLC/volume on {len(bad_syms)} symbols",
            flagged_symbols=bad_syms,
        )

    pos_share = float((v > 0).mean())
    if pos_share < min_positive_volume_share:
        zero_syms = tuple(sorted(today_bars.loc[v <= 0, "symbol"].astype(str).tolist()))
        return CheckResult(
            "ohlc_volume_sanity",
            False,
            f"Positive volume share {pos_share:.2%} below {min_positive_volume_share:.2%}",
            flagged_symbols=zero_syms,
        )
    return CheckResult("ohlc_volume_sanity", True, f"All {len(today_bars)} rows valid")


def _check_jump_guard(
    today_bars: pd.DataFrame,
    causal_bars: pd.DataFrame,
    corp_actions: pd.DataFrame,
    trade_date: date,
    jump_guard_pct: float,
) -> CheckResult:
    if today_bars.empty:
        return CheckResult("jump_guard", False, "No bars to evaluate jump guard")

    prior_bars = causal_bars.loc[causal_bars["date"] < trade_date]
    prior_close_map: dict[str, float] = {}
    if not prior_bars.empty:
        latest_prior = prior_bars.sort_values("date").groupby("symbol", sort=False).tail(1)
        prior_close_map = dict(zip(latest_prior["symbol"].astype(str), latest_prior["close"].astype(float)))

    actions_today = corp_actions.copy()
    if not actions_today.empty:
        actions_today["ex_date"] = pd.to_datetime(actions_today["ex_date"]).dt.date
        actions_today = actions_today.loc[actions_today["ex_date"] == trade_date]

    unexplained: list[str] = []
    for row in today_bars.itertuples(index=False):
        sym = str(row.symbol)
        close_px = float(row.close)
        prev_px = prior_close_map.get(sym)
        if prev_px is None and pd.notna(row.prev_close):
            prev_px = float(row.prev_close)
        if prev_px is None or prev_px <= 0:
            continue

        move_pct = abs(close_px / prev_px - 1.0) * 100.0
        if move_pct > jump_guard_pct:
            sym_actions = (
                actions_today.loc[actions_today["symbol"] == sym]
                if not actions_today.empty
                else actions_today
            )
            if not jump_reconciled_by_action(prev_px, close_px, sym_actions, jump_guard_pct):
                unexplained.append(sym)

    if unexplained:
        return CheckResult(
            "jump_guard",
            False,
            f"Unexplained >{jump_guard_pct:.1f}% price jump on {len(unexplained)} symbols",
            flagged_symbols=tuple(sorted(unexplained)),
        )
    return CheckResult("jump_guard", True, f"No unexplained jumps > {jump_guard_pct:.1f}%")


def _check_second_source(
    today_bars: pd.DataFrame,
    second_source: pd.DataFrame | None,
    trade_date: date,
    max_diff_pct: float,
) -> CheckResult:
    if second_source is None or second_source.empty:
        return CheckResult("crosscheck", True, "No second source provided; skipped")
    mismatches = compare_second_source(
        today_bars,
        second_source,
        trade_date=trade_date,
        max_diff_pct=max_diff_pct,
    )
    if mismatches:
        syms = tuple(sorted({m.symbol for m in mismatches}))
        return CheckResult(
            "crosscheck",
            False,
            f"{len(mismatches)} close mismatches > {max_diff_pct:.2f}%",
            flagged_symbols=syms,
        )
    return CheckResult("crosscheck", True, f"Second source within {max_diff_pct:.2f}%")
