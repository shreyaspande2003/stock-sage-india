"""Portfolio target sizing, turnover buffer, tax deferral, and order-sheet construction (§3.3–3.6)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

from stocksage.config import StrategyMomentumBody
from stocksage.portfolio.tax_lots import TaxLot
from stocksage.signals.momentum import SignalSnapshot


@dataclass(frozen=True, slots=True)
class PlannedOrder:
    date: date
    symbol: str
    side: Literal["BUY", "SELL"]
    qty: int
    order_type: Literal["limit_at_open", "market_at_open"]
    limit_price: float | None
    reason: str
    stop_level: float | None = None


def _can_tax_defer(
    *,
    symbol: str,
    rank: int | None,
    price: float,
    lots: list[TaxLot],
    trade_date: date,
    trend_state: str,
    n: int,
    buffer_mult: float,
    defer_window_days: int,
    ltcg_holding_days: int = 365,
) -> bool:
    """Defer soft exits (rank in (2N, 3N]) that are profitable & within ``defer_window_days`` of LTCG."""
    if defer_window_days <= 0 or trend_state == "OFF" or rank is None:
        return False
    soft_min = round(n * buffer_mult) + 1
    soft_max = 3 * n
    if not (soft_min <= rank <= soft_max):
        return False
    for lot in lots:
        if lot.remaining <= 0:
            continue
        held_days = (trade_date - lot.buy_date).days
        days_to_lt = (ltcg_holding_days + 1) - held_days
        if 0 < days_to_lt <= defer_window_days and price > lot.buy_price:
            return True
    return False


def _liquidity_capped_qty(
    desired_qty: int,
    price: float,
    median_value_60d: float | None,
    max_order_pct: float,
) -> int:
    if desired_qty <= 0 or price <= 0:
        return 0
    if median_value_60d is None or median_value_60d <= 0:
        return desired_qty
    max_notional = median_value_60d * (max_order_pct / 100.0)
    max_shares = int(max_notional // price)
    return min(desired_qty, max_shares)


def construct_orders(
    *,
    trade_date: date,
    nav: float,
    cash: float,
    held_qty: dict[str, int],
    held_lots: dict[str, list[TaxLot]],
    signals: SignalSnapshot,
    median_value_map: dict[str, float],
    effective_exposure: float,
    trend_state: str,
    stop_triggered: frozenset[str],
    is_rebalance_day: bool,
    exits_only: bool,
    monthly_buy_frozen: bool,
    cfg: StrategyMomentumBody,
    sector_map: dict[str, str] | None = None,
    raw_close_map: dict[str, float] | None = None,
) -> list[PlannedOrder]:
    """Build deterministic daily or rebalance order sheet using strictly causal snapshot data."""
    if nav <= 0:
        return []

    sig_df = signals.signals
    rank_map: dict[str, int | None] = {
        str(r.symbol): (int(r.rank) if r.rank is not None and str(r.rank) != "<NA>" and r.rank == r.rank else None)
        for r in sig_df.itertuples(index=False)
    }
    flags_map: dict[str, set[str]] = {
        str(r.symbol): set(str(r.flags).split("|"))
        for r in sig_df.itertuples(index=False)
    }

    price_source = raw_close_map or signals.close_map
    n = cfg.selection.n
    buffer_rank = round(n * cfg.selection.buffer_multiple)
    tol = cfg.rebalance.limit_tolerance_pct / 100.0
    max_order_pct = cfg.risk.max_order_pct_of_median_value
    sectors = sector_map or {}

    orders: list[PlannedOrder] = []
    held_after_sells: dict[str, int] = dict(held_qty)

    # 1. Hard exits (checked every session, including exits_only days)
    for sym in sorted(held_qty):
        qty = held_qty[sym]
        if qty <= 0:
            continue
        px = price_source.get(sym)
        if px is None or px <= 0:
            continue

        rk = rank_map.get(sym)
        adj_px = signals.close_map.get(sym)
        sma = signals.sma200_map.get(sym)
        below_sma = adj_px is not None and sma is not None and adj_px < sma

        sell_reason: str | None = None
        if sym in stop_triggered:
            sell_reason = "CATASTROPHIC_STOP"
        elif effective_exposure <= 0.0:
            sell_reason = "EXPOSURE_ZERO"
        elif below_sma:
            sell_reason = "BELOW_SMA200"
        elif (rk is None or rk > buffer_rank) and not _can_tax_defer(
            symbol=sym,
            rank=rk,
            price=px,
            lots=held_lots.get(sym, []),
            trade_date=trade_date,
            trend_state=trend_state,
            n=n,
            buffer_mult=cfg.selection.buffer_multiple,
            defer_window_days=cfg.rebalance.tax_defer_window_days,
        ):
            sell_reason = "RANK_EXIT"

        if sell_reason is not None:
            sell_q = _liquidity_capped_qty(qty, px, median_value_map.get(sym), max_order_pct)
            if sell_q > 0:
                limit_px = round(px * (1.0 - tol), 2) if cfg.rebalance.order_type == "limit_at_open" else None
                orders.append(
                    PlannedOrder(
                        date=trade_date,
                        symbol=sym,
                        side="SELL",
                        qty=sell_q,
                        order_type=cfg.rebalance.order_type,
                        limit_price=limit_px,
                        reason=sell_reason,
                    )
                )
                held_after_sells[sym] = qty - sell_q

    # 2. Weight & exposure trims (asymmetry: risk cuts happen immediately; trims if > trim_above or E dropped)
    total_eq_val_after_exits = sum(
        held_after_sells[s] * price_source[s]
        for s in held_after_sells
        if held_after_sells[s] > 0 and s in price_source
    )
    target_equity_budget = effective_exposure * nav
    per_name_target_w = min(effective_exposure / n, cfg.weights.max_weight) if effective_exposure > 0 else 0.0

    for sym in sorted(held_after_sells):
        qty = held_after_sells[sym]
        if qty <= 0 or sym not in price_source:
            continue
        px = price_source[sym]
        w = (qty * px) / nav
        target_shares = int((per_name_target_w * nav) // px) if per_name_target_w > 0 else 0
        # Trim if exceeding single-stock hard cap (trim_above=12%) OR aggregate equity exceeds budget after E cut
        needs_cap_trim = w > cfg.weights.trim_above
        needs_exposure_trim = (effective_exposure > 0) and (total_eq_val_after_exits > target_equity_budget * 1.02) and (qty > target_shares)
        if needs_cap_trim or needs_exposure_trim:
            trim_q = _liquidity_capped_qty(qty - target_shares, px, median_value_map.get(sym), max_order_pct)
            if trim_q > 0:
                limit_px = round(px * (1.0 - tol), 2) if cfg.rebalance.order_type == "limit_at_open" else None
                orders.append(
                    PlannedOrder(
                        date=trade_date,
                        symbol=sym,
                        side="SELL",
                        qty=trim_q,
                        order_type=cfg.rebalance.order_type,
                        limit_price=limit_px,
                        reason="WEIGHT_TRIM" if needs_cap_trim else "EXPOSURE_TRIM",
                    )
                )
                held_after_sells[sym] = qty - trim_q
                total_eq_val_after_exits -= trim_q * px

    # 3. Rebalance additions (only on rebalance day, when quality gate passed & buys not frozen)
    if not is_rebalance_day or exits_only or monthly_buy_frozen or effective_exposure <= 0.0:
        return orders

    kept_syms = [s for s, q in sorted(held_after_sells.items()) if q > 0]
    slots_left = max(0, n - len(kept_syms))

    sector_weight: dict[str, float] = {}
    for sym in kept_syms:
        sec = sectors.get(sym)
        if sec:
            sector_weight[sec] = sector_weight.get(sec, 0.0) + (held_after_sells[sym] * price_source[sym]) / nav

    buy_candidates = [
        (rank_map[sym] or 10**9, sym)
        for sym, fl in flags_map.items()
        if "BUY_CANDIDATE" in fl and sym not in kept_syms and sym in price_source
    ]
    buy_candidates.sort(key=lambda item: (item[0], item[1]))

    selected_syms = list(kept_syms)
    for _, cand in buy_candidates:
        if slots_left <= 0:
            break
        sec = sectors.get(cand)
        if sec and (sector_weight.get(sec, 0.0) + per_name_target_w > cfg.weights.sector_cap + 1e-9):
            continue
        selected_syms.append(cand)
        slots_left -= 1
        if sec:
            sector_weight[sec] = sector_weight.get(sec, 0.0) + per_name_target_w

    # Track available cash conservatively (current cash + estimated proceeds from today's planned sells)
    est_cash = cash + sum(
        o.qty * price_source[o.symbol] * 0.997
        for o in orders
        if o.side == "SELL" and o.symbol in price_source
    )

    for sym in sorted(selected_syms):
        px = price_source.get(sym)
        if px is None or px <= 0:
            continue
        cur_q = held_after_sells.get(sym, 0)
        target_q = int((per_name_target_w * nav) // px)
        if target_q <= cur_q:
            continue
        buy_q = _liquidity_capped_qty(target_q - cur_q, px, median_value_map.get(sym), max_order_pct)
        # Keep a small cost/slippage buffer (0.5%) so integer-share buys don't go cash-negative
        max_cash_shares = int((est_cash * 0.995) // px)
        buy_q = min(buy_q, max_cash_shares)
        if buy_q <= 0:
            continue
        est_cash -= buy_q * px * 1.005
        limit_px = round(px * (1.0 + tol), 2) if cfg.rebalance.order_type == "limit_at_open" else None
        orders.append(
            PlannedOrder(
                date=trade_date,
                symbol=sym,
                side="BUY",
                qty=buy_q,
                order_type=cfg.rebalance.order_type,
                limit_price=limit_px,
                reason="REBALANCE_BUY" if cur_q == 0 else "REBALANCE_TOPUP",
            )
        )

    return orders
