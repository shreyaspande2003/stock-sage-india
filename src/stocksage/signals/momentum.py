"""Risk-adjusted momentum signals, SMA200, 52w high, and ATR(14) (§3.3)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from stocksage.config import ScoreStrategyConfig, SelectionStrategyConfig


@dataclass(frozen=True, slots=True)
class SignalSnapshot:
    trade_date: date
    signals: pd.DataFrame
    close_map: dict[str, float]
    sma200_map: dict[str, float]
    high_52w_map: dict[str, float]
    atr14_map: dict[str, float]
    above_sma200_eligible_count: int
    eligible_pool_count: int


def _compute_atr14(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> float | None:
    if len(close) < period + 1:
        return None
    prev_c = close[:-1]
    tr = np.maximum(
        high[1:] - low[1:],
        np.maximum(np.abs(high[1:] - prev_c), np.abs(low[1:] - prev_c)),
    )
    if len(tr) < period:
        return None
    return float(np.mean(tr[-period:]))


def compute_momentum_signals(
    *,
    trade_date: date,
    bars_raw: pd.DataFrame,
    bars_adj: pd.DataFrame,
    universe_pit_today: pd.DataFrame,
    score_cfg: ScoreStrategyConfig,
    selection_cfg: SelectionStrategyConfig,
    extra_symbols: set[str] | None = None,
) -> SignalSnapshot:
    """Compute cross-sectional winsorised risk-adjusted momentum & technical indicators on ``trade_date``.

    Strictly causal: truncates all price inputs to ``date <= trade_date``.
    """
    empty_signals = pd.DataFrame(columns=["date", "symbol", "r6", "r12", "vol", "score", "rank", "flags"])
    if bars_adj.empty or universe_pit_today.empty:
        return SignalSnapshot(trade_date, empty_signals, {}, {}, {}, {}, 0, 0)

    eligible_df = universe_pit_today.loc[universe_pit_today["eligible"] == True]
    eligible_syms = set(eligible_df["symbol"].astype(str))
    tv_rank_map = {
        str(r.symbol): (int(r.traded_value_rank) if pd.notna(r.traded_value_rank) else 10**9)
        for r in universe_pit_today.itertuples(index=False)
    }
    target_syms = eligible_syms | (extra_symbols or set())
    if not target_syms:
        return SignalSnapshot(trade_date, empty_signals, {}, {}, {}, {}, 0, 0)

    adj = bars_adj.copy()
    if not isinstance(adj["date"].iloc[0], date):
        adj["date"] = pd.to_datetime(adj["date"]).dt.date
    adj = adj.loc[(adj["date"] <= trade_date) & (adj["symbol"].isin(target_syms))].sort_values(["symbol", "date"])

    raw = bars_raw.copy()
    if not raw.empty and not isinstance(raw["date"].iloc[0], date):
        raw["date"] = pd.to_datetime(raw["date"]).dt.date
    raw = raw.loc[(raw["date"] <= trade_date) & (raw["symbol"].isin(target_syms))].sort_values(["symbol", "date"])
    raw_by_sym = {str(s): g for s, g in raw.groupby("symbol", sort=False)}

    skip = score_cfg.skip_recent_sessions
    lookbacks = score_cfg.lookbacks_sessions
    vol_w = score_cfg.vol_window_sessions
    sma_n = selection_cfg.sma_filter_sessions

    close_map: dict[str, float] = {}
    sma200_map: dict[str, float] = {}
    high_52w_map: dict[str, float] = {}
    atr14_map: dict[str, float] = {}

    raw_rows: list[dict[str, object]] = []
    above_sma200_eligible = 0

    for sym, grp in adj.groupby("symbol", sort=True):
        sym_str = str(sym)
        if pd.to_datetime(grp["date"].iloc[-1]).date() != trade_date:
            continue

        closes = grp["adj_close"].to_numpy(dtype=np.float64)
        factors = grp["adj_factor"].to_numpy(dtype=np.float64)
        n_obs = len(closes)
        last_close = float(closes[-1])
        close_map[sym_str] = last_close

        sma200 = float(np.mean(closes[-sma_n:])) if n_obs >= sma_n else None
        if sma200 is not None:
            sma200_map[sym_str] = sma200
            if sym_str in eligible_syms and last_close > sma200:
                above_sma200_eligible += 1

        high_52w = float(np.max(closes[-252:])) if n_obs >= 2 else last_close
        high_52w_map[sym_str] = high_52w

        raw_sym = raw_by_sym.get(sym_str)
        if raw_sym is not None and len(raw_sym) == n_obs:
            atr = _compute_atr14(
                raw_sym["high"].to_numpy(dtype=np.float64) * factors,
                raw_sym["low"].to_numpy(dtype=np.float64) * factors,
                closes,
            )
            if atr is not None:
                atr14_map[sym_str] = atr

        # Volatility over last ``vol_window_sessions`` daily log returns
        vol_val: float | None = None
        if n_obs >= vol_w + 1:
            log_rets = np.diff(np.log(closes[-(vol_w + 1) :]))
            sd = float(np.std(log_rets, ddof=1)) * math.sqrt(252.0)
            if math.isfinite(sd) and sd > 1e-12:
                vol_val = sd

        end_idx = n_obs - 1 - skip
        ret_by_lb: list[float | None] = []
        for lb in lookbacks:
            start_idx = end_idx - lb
            if end_idx >= 0 and start_idx >= 0 and closes[start_idx] > 0:
                ret_by_lb.append(float(closes[end_idx] / closes[start_idx] - 1.0))
            else:
                ret_by_lb.append(None)

        r6 = ret_by_lb[0] if len(ret_by_lb) > 0 else None
        r12 = ret_by_lb[1] if len(ret_by_lb) > 1 else r6

        raw_rows.append(
            {
                "symbol": sym_str,
                "eligible": sym_str in eligible_syms,
                "r6": r6,
                "r12": r12,
                "rets": ret_by_lb,
                "vol": vol_val,
                "last_close": last_close,
                "sma200": sma200,
                "high_52w": high_52w,
            }
        )

    # Cross-sectional z-scoring strictly over eligible symbols that have complete lookbacks + vol
    scoreable_idx = [
        idx
        for idx, row in enumerate(raw_rows)
        if row["eligible"]
        and row["vol"] is not None
        and all(v is not None for v in row["rets"])  # type: ignore[union-attr]
    ]

    scores: dict[str, float] = {}
    if scoreable_idx:
        z_weighted = np.zeros(len(scoreable_idx), dtype=np.float64)
        for lb_i, w_i in enumerate(score_cfg.weights):
            ratios = np.array(
                [
                    float(raw_rows[row_i]["rets"][lb_i]) / float(raw_rows[row_i]["vol"])  # type: ignore[index,arg-type]
                    for row_i in scoreable_idx
                ],
                dtype=np.float64,
            )
            mean_r = float(np.mean(ratios))
            std_r = float(np.std(ratios, ddof=0))
            if std_r > 1e-12:
                z = np.clip((ratios - mean_r) / std_r, -score_cfg.winsor_z, score_cfg.winsor_z)
            else:
                z = np.zeros_like(ratios)
            z_weighted += w_i * z

        for pos, row_i in enumerate(scoreable_idx):
            scores[str(raw_rows[row_i]["symbol"])] = float(z_weighted[pos])

    # Sort scored symbols descending (deterministic tie-break via traded_value_rank, symbol)
    ranked_syms = sorted(
        scores.keys(),
        key=lambda s: (-scores[s], tv_rank_map.get(s, 10**9), s),
    )
    rank_map = {s: idx + 1 for idx, s in enumerate(ranked_syms)}

    sig_records: list[dict[str, object]] = []
    for row in raw_rows:
        sym_str = str(row["symbol"])
        sc = scores.get(sym_str)
        rk = rank_map.get(sym_str)
        sma200_v = row["sma200"]
        high52_v = float(row["high_52w"])
        last_c = float(row["last_close"])

        flags: list[str] = []
        above_sma = sma200_v is not None and last_c > float(sma200_v)
        near_high = high52_v > 0 and last_c >= selection_cfg.min_pct_of_52w_high * high52_v
        if above_sma:
            flags.append("ABOVE_SMA200")
        if near_high:
            flags.append("NEAR_52W_HIGH")
        if rk is not None and rk <= selection_cfg.n and above_sma and near_high and row["eligible"]:
            flags.append("BUY_CANDIDATE")
        if rk is not None and rk <= round(selection_cfg.n * selection_cfg.buffer_multiple) and above_sma:
            flags.append("HOLD_ELIGIBLE")

        sig_records.append(
            {
                "date": trade_date,
                "symbol": sym_str,
                "r6": row["r6"],
                "r12": row["r12"],
                "vol": row["vol"],
                "score": sc,
                "rank": rk,
                "flags": "|".join(flags) if flags else "NONE",
            }
        )

    signals_df = pd.DataFrame(sig_records).sort_values(["rank", "symbol"], na_position="last").reset_index(drop=True)
    return SignalSnapshot(
        trade_date=trade_date,
        signals=signals_df,
        close_map=close_map,
        sma200_map=sma200_map,
        high_52w_map=high_52w_map,
        atr14_map=atr14_map,
        above_sma200_eligible_count=above_sma200_eligible,
        eligible_pool_count=len(eligible_syms),
    )
