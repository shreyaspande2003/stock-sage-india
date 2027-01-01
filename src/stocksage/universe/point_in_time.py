"""Point-in-time NSE equity universe construction without survivorship bias (§3.2)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from stocksage.config import UniverseStrategyConfig
from stocksage.ingest.corp_actions import jump_reconciled_by_action


def _is_circuit_locked_row(open_px: float, high_px: float, low_px: float, close_px: float, prev_close: float) -> bool:
    if not (open_px == high_px == low_px == close_px):
        return False
    if prev_close <= 0 or not np.isfinite(prev_close):
        return False
    return abs(close_px / prev_close - 1.0) >= 0.015


def build_universe_pit(
    *,
    trade_date: date,
    bars_raw: pd.DataFrame,
    cfg: UniverseStrategyConfig,
    corp_actions: pd.DataFrame | None = None,
    asm_gsm_symbols: set[str] | None = None,
) -> tuple[pd.DataFrame, dict[str, float]]:
    """Build point-in-time ``universe_pit`` table for ``trade_date`` plus 60d median traded value map.

    Strictly causal: filters inputs to ``date <= trade_date``.
    """
    empty_df = pd.DataFrame(columns=["date", "symbol", "eligible", "traded_value_rank", "reasons"])
    if bars_raw.empty:
        return empty_df, {}

    bars = bars_raw.copy()
    if not isinstance(bars["date"].iloc[0], date):
        bars["date"] = pd.to_datetime(bars["date"]).dt.date
    bars = bars.loc[(bars["date"] <= trade_date) & (bars["series"].isin(cfg.series))].copy()
    if bars.empty:
        return empty_df, {}

    today_bars = bars.loc[bars["date"] == trade_date]
    if today_bars.empty:
        return empty_df, {}

    actions_today = pd.DataFrame()
    if corp_actions is not None and not corp_actions.empty:
        ca = corp_actions.copy()
        ca["ex_date"] = pd.to_datetime(ca["ex_date"]).dt.date
        actions_today = ca.loc[ca["ex_date"] == trade_date]

    asm_set = asm_gsm_symbols or set()
    min_value_inr = cfg.min_median_traded_value_cr * 1e7

    bars = bars.sort_values(["symbol", "date"])
    active_syms = set(today_bars["symbol"].astype(str))
    candidates: list[dict[str, object]] = []
    median_value_map: dict[str, float] = {}

    for sym, grp in bars.groupby("symbol", sort=True):
        sym_str = str(sym)
        if sym_str not in active_syms:
            continue

        reasons: list[str] = []
        history_len = len(grp)
        if history_len < cfg.min_history_sessions:
            reasons.append("FAIL:HISTORY")

        last_row = grp.iloc[-1]
        close_px = float(last_row["close"])
        if close_px < cfg.min_price:
            reasons.append("FAIL:PRICE")

        tail60 = grp.tail(60)
        med_val = float(tail60["value"].median())
        median_value_map[sym_str] = med_val
        if med_val < min_value_inr:
            reasons.append("FAIL:LIQUIDITY")

        if sym_str in asm_set:
            reasons.append("FAIL:ASM_GSM")

        tail20 = grp.tail(20)
        prev_closes = grp["close"].shift(1).tail(20)
        circuit_count = 0
        for row_t, prev_c in zip(tail20.itertuples(index=False), prev_closes.to_numpy()):
            pc = float(prev_c) if np.isfinite(prev_c) else (
                float(row_t.prev_close) if pd.notna(row_t.prev_close) else float("nan")
            )
            if _is_circuit_locked_row(float(row_t.open), float(row_t.high), float(row_t.low), float(row_t.close), pc):
                circuit_count += 1
        if circuit_count >= cfg.exclude_if_circuit_sessions_last20_at_least:
            reasons.append("FAIL:CIRCUITS")

        # Unexplained jump check vs prior session close (or row.prev_close)
        prev_c_last = (
            float(grp.iloc[-2]["close"])
            if history_len >= 2
            else (float(last_row["prev_close"]) if pd.notna(last_row["prev_close"]) else float("nan"))
        )
        if np.isfinite(prev_c_last) and prev_c_last > 0:
            jump_pct = abs(close_px / prev_c_last - 1.0) * 100.0
            if jump_pct > cfg.jump_guard_pct:
                sym_ca = actions_today.loc[actions_today["symbol"] == sym_str] if not actions_today.empty else actions_today
                if not jump_reconciled_by_action(prev_c_last, close_px, sym_ca, cfg.jump_guard_pct):
                    reasons.append("FAIL:UNEXPLAINED_JUMP")

        candidates.append(
            {
                "symbol": sym_str,
                "med_val": med_val,
                "pre_ok": len(reasons) == 0,
                "reasons": reasons,
            }
        )

    # Rank pre-eligible symbols descending by 60d median traded value (tie-break alphabetically).
    pre_ok = sorted(
        [c for c in candidates if c["pre_ok"]],
        key=lambda c: (-float(c["med_val"]), str(c["symbol"])),
    )
    rank_by_sym: dict[str, int] = {str(c["symbol"]): idx + 1 for idx, c in enumerate(pre_ok)}

    out_rows: list[dict[str, object]] = []
    for c in candidates:
        sym_str = str(c["symbol"])
        tv_rank = rank_by_sym.get(sym_str)
        reasons_list = list(c["reasons"])  # type: ignore[arg-type]
        if tv_rank is not None and tv_rank <= cfg.pool_size:
            eligible = True
            reason_str = "ELIGIBLE"
        else:
            eligible = False
            if tv_rank is not None:
                reasons_list.append("FAIL:OUTSIDE_POOL")
            reason_str = ";".join(reasons_list)

        out_rows.append(
            {
                "date": trade_date,
                "symbol": sym_str,
                "eligible": eligible,
                "traded_value_rank": tv_rank,
                "reasons": reason_str,
            }
        )

    result = pd.DataFrame(out_rows).sort_values("symbol").reset_index(drop=True)
    return result, median_value_map
