"""Validation baselines, random-rank study, and noise/planted-momentum checker tests (§3.9, §4.5)."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Literal

import numpy as np
import pandas as pd

from stocksage.config import ResolvedAppConfig
from stocksage.research.backtest import BacktestResult, run_backtest
from stocksage.research.stats import PerformanceMetrics, compute_performance_metrics
from stocksage.signals.momentum import SignalSnapshot


def run_index_buy_and_hold(
    *,
    index_levels: pd.DataFrame,
    index_name: str,
    start_date: date,
    end_date: date,
    initial_capital: float = 1_000_000.0,
    annual_expense_ratio: float = 0.0,
    apply_exit_ltcg: bool = False,
    ltcg_rate: float = 0.125,
    ltcg_exemption: float = 125_000.0,
    cess_rate: float = 0.04,
) -> tuple[pd.DataFrame, PerformanceMetrics]:
    """Simulate holding Nifty 500 TRI or a passive Nifty200 Momentum 30 TRI fund net of TER & exit tax."""
    idx = index_levels.copy()
    idx["date"] = pd.to_datetime(idx["date"]).dt.date
    sub = (
        idx.loc[(idx["index"] == index_name) & (idx["date"] >= start_date) & (idx["date"] <= end_date)]
        .sort_values("date")
        .reset_index(drop=True)
    )
    if sub.empty:
        empty = pd.DataFrame(columns=["date", "nav", "cash", "exposure", "drawdown"])
        return empty, compute_performance_metrics(empty)

    levels = sub["level"].to_numpy(dtype=np.float64)
    ratios = levels / levels[0]
    daily_ter = annual_expense_ratio / 252.0
    drag = np.cumprod(np.where(np.arange(len(ratios)) == 0, 1.0, 1.0 - daily_ter))
    navs = initial_capital * ratios * drag

    if apply_exit_ltcg and len(navs) > 1:
        gain = max(0.0, float(navs[-1]) - initial_capital)
        taxable = max(0.0, gain - ltcg_exemption)
        exit_tax = taxable * ltcg_rate * (1.0 + cess_rate)
        navs[-1] -= exit_tax

    peaks = np.maximum.accumulate(navs)
    dds = (peaks - navs) / peaks * 100.0
    nav_df = pd.DataFrame(
        {
            "date": sub["date"],
            "nav": navs,
            "cash": 0.0,
            "exposure": 1.0,
            "drawdown": dds,
        }
    )
    return nav_df, compute_performance_metrics(nav_df)


def run_passive_momentum_hurdle(
    *,
    index_levels: pd.DataFrame,
    start_date: date,
    end_date: date,
    index_name: str = "NIFTY200_MOMENTUM_30",
    initial_capital: float = 1_000_000.0,
    annual_expense_ratio: float = 0.003,
) -> tuple[pd.DataFrame, PerformanceMetrics]:
    """Simulate the passive Nifty200 Momentum 30 index-fund hurdle net of TER and exit LTCG."""
    return run_index_buy_and_hold(
        index_levels=index_levels,
        index_name=index_name,
        start_date=start_date,
        end_date=end_date,
        initial_capital=initial_capital,
        annual_expense_ratio=annual_expense_ratio,
        apply_exit_ltcg=True,
    )


def run_index_200sma_timing(
    *,
    index_levels: pd.DataFrame,
    index_name: str,
    start_date: date,
    end_date: date,
    cfg: ResolvedAppConfig,
    initial_capital: float = 1_000_000.0,
) -> tuple[pd.DataFrame, PerformanceMetrics]:
    """Hurdle: index trend timing only (200-SMA ±2% hysteresis, idle cash in liquid sleeve)."""
    idx = index_levels.copy()
    idx["date"] = pd.to_datetime(idx["date"]).dt.date
    sub = idx.loc[(idx["index"] == index_name) & (idx["date"] <= end_date)].sort_values("date").reset_index(drop=True)
    if sub.empty:
        empty = pd.DataFrame(columns=["date", "nav", "cash", "exposure", "drawdown"])
        return empty, compute_performance_metrics(empty)

    ov = cfg.strategy.strategy_momentum.overlay
    band = ov.trend_band_pct / 100.0
    daily_cash_ret = (cfg.tax.cash_sleeve.annual_yield / 252.0) * (1.0 - cfg.tax.cash_sleeve.slab_rate)

    levels = sub["level"].to_numpy(dtype=np.float64)
    dates = sub["date"].tolist()
    nav = initial_capital
    invested = False
    trend_on = True
    rows: list[dict[str, object]] = []
    peak = initial_capital

    for i, d in enumerate(dates):
        if i > 0 and d >= start_date:
            idx_ret = levels[i] / levels[i - 1] - 1.0
            nav *= (1.0 + idx_ret) if invested else (1.0 + daily_cash_ret)
        sma = float(np.mean(levels[max(0, i - ov.trend_sma_sessions + 1) : i + 1]))
        if i + 1 >= ov.trend_sma_sessions:
            if levels[i] > (1.0 + band) * sma:
                trend_on = True
            elif levels[i] < (1.0 - band) * sma:
                trend_on = False
        invested = trend_on
        if d >= start_date:
            peak = max(peak, nav)
            dd = (peak - nav) / peak * 100.0
            rows.append({"date": d, "nav": nav, "cash": 0.0 if invested else nav, "exposure": 1.0 if invested else 0.0, "drawdown": dd})

    nav_df = pd.DataFrame(rows)
    return nav_df, compute_performance_metrics(nav_df)


def make_random_rank_override(seed: int, n_top: int = 20, buffer_mult: float = 2.0):
    """Replace momentum scores/ranks inside ``SignalSnapshot`` with monthly-persistent random ranks.

    Re-shuffling once per calendar month (instead of daily) preserves the same turnover/buffer
    mechanics as the momentum core per Spec §3.9.
    """
    rng = np.random.default_rng(seed)
    cached_ym: tuple[int, int] | None = None
    cached_order: list[str] = []

    def _override(d: date, snap: SignalSnapshot, _univ: pd.DataFrame) -> SignalSnapshot:
        nonlocal cached_ym, cached_order
        df = snap.signals.copy()
        if df.empty:
            return snap
        eligible_mask = df["score"].notna()
        eligible_syms = sorted(df.loc[eligible_mask, "symbol"].tolist())
        if not eligible_syms:
            return snap

        ym = (d.year, d.month)
        if cached_ym != ym or not cached_order:
            cached_ym = ym
            cached_order = list(eligible_syms)
            rng.shuffle(cached_order)
        else:
            # Keep relative order of continuing symbols and append any newly eligible ones deterministically
            elig_set = set(eligible_syms)
            kept = [s for s in cached_order if s in elig_set]
            newcomers = [s for s in eligible_syms if s not in kept]
            rng.shuffle(newcomers)
            cached_order = kept + newcomers

        rand_rank = {s: idx + 1 for idx, s in enumerate(cached_order)}
        df["rank"] = df["symbol"].map(rand_rank)

        new_flags: list[str] = []
        buf = round(n_top * buffer_mult)
        for r in df.itertuples(index=False):
            fl = set(str(r.flags).split("|")) - {"BUY_CANDIDATE", "HOLD_ELIGIBLE", "NONE"}
            rk = rand_rank.get(str(r.symbol))
            if rk is not None and rk <= n_top and "ABOVE_SMA200" in fl and "NEAR_52W_HIGH" in fl:
                fl.add("BUY_CANDIDATE")
            if rk is not None and rk <= buf and "ABOVE_SMA200" in fl:
                fl.add("HOLD_ELIGIBLE")
            new_flags.append("|".join(sorted(fl)) if fl else "NONE")
        df["flags"] = new_flags
        return replace(snap, signals=df)

    return _override


@dataclass(frozen=True, slots=True)
class RandomRankStudyResult:
    strategy_cagr_pct: float
    random_cagrs_pct: tuple[float, ...]
    percentile_rank: float
    passed: bool


def run_random_rank_study(
    *,
    bars_raw: pd.DataFrame,
    corp_actions: pd.DataFrame,
    index_levels: pd.DataFrame,
    cfg: ResolvedAppConfig,
    strategy_result: BacktestResult,
    n_seeds: int = 25,
    start_date: date | None = None,
    end_date: date | None = None,
    initial_capital: float = 1_000_000.0,
    min_percentile: float = 95.0,
) -> RandomRankStudyResult:
    """Compare strategy net CAGR against ``n_seeds`` random-rank portfolios on the same engine."""
    mom_sel = cfg.strategy.strategy_momentum.selection
    rand_cagrs: list[float] = []
    for s in range(n_seeds):
        override = make_random_rank_override(seed=10_000 + s, n_top=mom_sel.n, buffer_mult=mom_sel.buffer_multiple)
        res = run_backtest(
            bars_raw=bars_raw,
            corp_actions=corp_actions,
            index_levels=index_levels,
            cfg=cfg,
            initial_capital=initial_capital,
            start_date=start_date,
            end_date=end_date,
            rank_override_fn=override,
            run_quality_checks=False,
        )
        rand_cagrs.append(res.metrics.cagr_pct)

    strat_cagr = strategy_result.metrics.cagr_pct
    below = sum(1 for c in rand_cagrs if c <= strat_cagr)
    pct = (below / len(rand_cagrs) * 100.0) if rand_cagrs else 0.0
    return RandomRankStudyResult(
        strategy_cagr_pct=strat_cagr,
        random_cagrs_pct=tuple(rand_cagrs),
        percentile_rank=pct,
        passed=pct >= min_percentile,
    )


def generate_synthetic_market(
    *,
    mode: Literal["random_walk", "planted_momentum"],
    n_symbols: int = 40,
    n_sessions: int = 620,
    start_date: date = date(2023, 1, 2),
    seed: int = 42,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Generate deterministic NSE-shaped OHLCV + index series for checker-check tests (§4.5, §6.9)."""
    rng = np.random.default_rng(seed)
    dates: list[date] = []
    cur = start_date
    while len(dates) < n_sessions:
        if cur.weekday() < 5:
            dates.append(cur)
        cur += timedelta(days=1)

    rows: list[dict[str, object]] = []
    market_closes = np.zeros(n_sessions, dtype=np.float64)

    for s_idx in range(n_symbols):
        sym = f"SYM{s_idx:03d}"
        price = 500.0 + 10.0 * s_idx
        prev_c = price
        regime_mu = 0.0004
        # In planted_momentum, persistent winners switch cleanly only once slowly across years,
        # giving 6m-12m lookbacks strong continuation edge vs pure i.i.d. noise.
        if mode == "planted_momentum":
            base_alpha = 0.0014 if s_idx < n_symbols // 3 else (-0.0001 if s_idx >= 2 * n_symbols // 3 else 0.0005)
        else:
            base_alpha = 0.00035

        prices = np.empty(n_sessions, dtype=np.float64)
        for t in range(n_sessions):
            if mode == "planted_momentum" and t == n_sessions // 2:
                # Slowly rotate leadership mid-sample so momentum must actually track winners.
                if s_idx < n_symbols // 3:
                    base_alpha = -0.0001
                elif s_idx >= 2 * n_symbols // 3:
                    base_alpha = 0.0016
            drift = base_alpha if mode == "planted_momentum" else regime_mu
            daily_ret = float(rng.normal(drift, 0.015))
            open_px = max(60.0, prev_c * (1.0 + float(rng.normal(0.0, 0.002))))
            close_px = max(60.0, prev_c * math.exp(daily_ret))
            high_px = max(open_px, close_px) * 1.008
            low_px = min(open_px, close_px) * 0.992
            vol = int(200_000 + rng.integers(0, 80_000))
            rows.append(
                {
                    "symbol": sym,
                    "date": dates[t],
                    "open": round(open_px, 2),
                    "high": round(high_px, 2),
                    "low": round(low_px, 2),
                    "close": round(close_px, 2),
                    "prev_close": round(prev_c, 2),
                    "volume": vol,
                    "value": round(close_px * vol, 2),
                    "series": "EQ",
                    "isin": f"INE000{s_idx:06d}",
                    "source": "synthetic",
                    "file_hash": "synthetic",
                }
            )
            prices[t] = close_px
            prev_c = close_px

        market_closes += prices / prices[0]

    market_closes = (market_closes / n_symbols) * 20_000.0
    index_df = pd.DataFrame(
        [
            {"index": "NIFTY_500", "date": d, "level": float(lvl), "is_total_return": True}
            for d, lvl in zip(dates, market_closes)
        ]
    )
    empty_ca = pd.DataFrame(columns=["symbol", "ex_date", "type", "ratio", "amount", "source"])
    return pd.DataFrame(rows), empty_ca, index_df
