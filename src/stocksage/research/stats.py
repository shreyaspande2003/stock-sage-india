"""Performance metrics, bootstrap CIs, Deflated Sharpe Ratio, and PBO (§4.5)."""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

_EULER_GAMMA = 0.5772156649015329


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_ppf(p: float) -> float:
    """Acklam's rational approximation for inverse standard normal CDF (1e-9 accuracy)."""
    if p <= 0.0:
        return -math.inf
    if p >= 1.0:
        return math.inf
    a = (-3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02, 1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00)
    b = (-5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02, 6.680131188771972e01, -1.328068155288572e01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00, -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00, 3.754408661907416e00)
    plow, phigh = 0.02425, 1.0 - 0.02425
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
    if p > phigh:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)


@dataclass(frozen=True, slots=True)
class PerformanceMetrics:
    cagr_pct: float
    annual_vol_pct: float
    sharpe: float
    sortino: float
    max_drawdown_pct: float
    calmar: float
    annual_turnover_pct: float
    total_return_pct: float
    n_sessions: int
    calendar_year_returns_pct: dict[int, float]


def compute_performance_metrics(
    nav_daily: pd.DataFrame,
    *,
    one_way_traded_notional: float = 0.0,
) -> PerformanceMetrics:
    """Compute portfolio return, risk, drawdown, turnover, and yearly breakdown."""
    if nav_daily.empty or len(nav_daily) < 2:
        return PerformanceMetrics(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, len(nav_daily), {})

    df = nav_daily.copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values("date").reset_index(drop=True)
    nav = df["nav"].to_numpy(dtype=np.float64)

    rets = nav[1:] / nav[:-1] - 1.0
    n_days = len(nav)
    years = max((df["date"].iloc[-1] - df["date"].iloc[0]).days / 365.25, len(rets) / 252.0)

    total_ret = nav[-1] / nav[0] - 1.0
    cagr = ((nav[-1] / nav[0]) ** (1.0 / years) - 1.0) if years > 0 and nav[-1] > 0 else 0.0

    vol_ann = float(np.std(rets, ddof=1) * math.sqrt(252.0)) if len(rets) > 1 else 0.0
    mean_ann = float(np.mean(rets) * 252.0)
    sharpe = (mean_ann / vol_ann) if vol_ann > 1e-12 else 0.0

    downside = rets[rets < 0.0]
    downside_vol = float(np.sqrt(np.mean(downside**2)) * math.sqrt(252.0)) if len(downside) > 0 else 0.0
    sortino = (mean_ann / downside_vol) if downside_vol > 1e-12 else 0.0

    peaks = np.maximum.accumulate(nav)
    drawdowns = (peaks - nav) / peaks * 100.0
    max_dd = float(np.max(drawdowns))
    calmar = (cagr * 100.0 / max_dd) if max_dd > 1e-9 else 0.0

    avg_nav = float(np.mean(nav))
    annual_turnover = (one_way_traded_notional / avg_nav / years * 100.0) if avg_nav > 0 and years > 0 else 0.0

    # Calendar year returns using sequential NAV endpoints across consecutive years
    df["year"] = df["date"].dt.year
    yearly_returns: dict[int, float] = {}
    prev_end_nav = float(nav[0])
    for yr, grp in df.groupby("year", sort=True):
        end_nav = float(grp["nav"].iloc[-1])
        yearly_returns[int(yr)] = (end_nav / prev_end_nav - 1.0) * 100.0
        prev_end_nav = end_nav

    return PerformanceMetrics(
        cagr_pct=cagr * 100.0,
        annual_vol_pct=vol_ann * 100.0,
        sharpe=sharpe,
        sortino=sortino,
        max_drawdown_pct=max_dd,
        calmar=calmar,
        annual_turnover_pct=annual_turnover,
        total_return_pct=total_ret * 100.0,
        n_sessions=n_days,
        calendar_year_returns_pct=yearly_returns,
    )


def deflated_sharpe_ratio(
    daily_returns: np.ndarray,
    *,
    n_trials: int,
    variance_of_trial_sharpes: float | None = None,
) -> float:
    """Compute Bailey & Lopez de Prado (2014) Deflated Sharpe Ratio probability in [0, 1]."""
    r = np.asarray(daily_returns, dtype=np.float64)
    r = r[np.isfinite(r)]
    t = len(r)
    if t < 5 or np.std(r, ddof=1) <= 1e-12:
        return 0.0

    sr_obs = float(np.mean(r) / np.std(r, ddof=1))  # per-period (daily) Sharpe
    centered = r - np.mean(r)
    m2 = float(np.mean(centered**2))
    m3 = float(np.mean(centered**3))
    m4 = float(np.mean(centered**4))
    skew = m3 / (m2**1.5) if m2 > 0 else 0.0
    kurt = m4 / (m2**2) if m2 > 0 else 3.0

    if n_trials <= 1:
        sr_0 = 0.0
    else:
        v_sr = variance_of_trial_sharpes if variance_of_trial_sharpes is not None else (1.0 / max(t, 1))
        sigma_sr = math.sqrt(max(v_sr, 0.0))
        z1 = _norm_ppf(1.0 - 1.0 / n_trials)
        z2 = _norm_ppf(1.0 - 1.0 / (n_trials * math.e))
        sr_0 = sigma_sr * ((1.0 - _EULER_GAMMA) * z1 + _EULER_GAMMA * z2)

    denom_sq = 1.0 - skew * sr_obs + ((kurt - 1.0) / 4.0) * (sr_obs**2)
    denom = math.sqrt(max(denom_sq / max(t - 1, 1), 1e-12))
    z_stat = (sr_obs - sr_0) / denom
    return _norm_cdf(z_stat)


def probability_of_backtest_overfitting(
    trial_returns_matrix: np.ndarray,
    *,
    n_splits: int = 8,
) -> float:
    """Compute CSCV Probability of Backtest Overfitting (Bailey et al., 2017).

    ``trial_returns_matrix`` has shape ``(n_sessions, n_trials)``.
    """
    m = np.asarray(trial_returns_matrix, dtype=np.float64)
    if m.ndim != 2 or m.shape[1] < 2 or m.shape[0] < n_splits * 4:
        return 1.0
    if n_splits % 2 != 0 or n_splits < 4:
        raise ValueError("n_splits must be an even integer >= 4")

    blocks = np.array_split(m, n_splits, axis=0)
    half = n_splits // 2
    logits: list[float] = []

    for is_indices in itertools.combinations(range(n_splits), half):
        is_set = set(is_indices)
        oos_indices = [i for i in range(n_splits) if i not in is_set]
        is_mat = np.vstack([blocks[i] for i in is_indices])
        oos_mat = np.vstack([blocks[i] for i in oos_indices])

        is_std = np.std(is_mat, axis=0, ddof=1)
        oos_std = np.std(oos_mat, axis=0, ddof=1)
        is_sr = np.where(is_std > 1e-12, np.mean(is_mat, axis=0) / is_std, -np.inf)
        oos_sr = np.where(oos_std > 1e-12, np.mean(oos_mat, axis=0) / oos_std, -np.inf)

        best_is = int(np.argmax(is_sr))
        # Relative rank w in (0, 1) of selected strategy's OOS Sharpe among all trials
        rank_pos = float(np.sum(oos_sr <= oos_sr[best_is]))
        w = np.clip(rank_pos / (m.shape[1] + 1), 1e-6, 1.0 - 1e-6)
        logits.append(math.log(w / (1.0 - w)))

    if not logits:
        return 1.0
    return float(np.mean(np.array(logits) <= 0.0))


def monthly_block_bootstrap(
    strategy_daily_returns: np.ndarray,
    benchmark_daily_returns: np.ndarray,
    *,
    block_size: int = 21,
    n_draws: int = 5000,
    confidence_pct: float = 90.0,
    seed: int = 42,
) -> tuple[float, float, float]:
    """Block-bootstrap annualized excess CAGR (%) between strategy and benchmark."""
    s = np.asarray(strategy_daily_returns, dtype=np.float64)
    b = np.asarray(benchmark_daily_returns, dtype=np.float64)
    n = min(len(s), len(b))
    if n < block_size:
        return 0.0, 0.0, 0.0
    s, b = s[:n], b[:n]

    n_blocks = max(1, n // block_size)
    s_blocks = [s[i * block_size : (i + 1) * block_size] for i in range(n_blocks)]
    b_blocks = [b[i * block_size : (i + 1) * block_size] for i in range(n_blocks)]

    rng = np.random.default_rng(seed)
    excess_cagrs = np.empty(n_draws, dtype=np.float64)
    years = (n_blocks * block_size) / 252.0

    for d in range(n_draws):
        picks = rng.integers(0, n_blocks, size=n_blocks)
        s_sample = np.concatenate([s_blocks[i] for i in picks])
        b_sample = np.concatenate([b_blocks[i] for i in picks])
        s_cagr = float(np.prod(1.0 + s_sample) ** (1.0 / years) - 1.0) * 100.0
        b_cagr = float(np.prod(1.0 + b_sample) ** (1.0 / years) - 1.0) * 100.0
        excess_cagrs[d] = s_cagr - b_cagr

    alpha = (100.0 - confidence_pct) / 2.0
    lo = float(np.percentile(excess_cagrs, alpha))
    hi = float(np.percentile(excess_cagrs, 100.0 - alpha))
    return float(np.mean(excess_cagrs)), lo, hi
