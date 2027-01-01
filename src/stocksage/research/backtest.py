"""Deterministic, strictly causal, event-driven backtester using shared execution & tax engines (§4.2, §6.4)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

import pandas as pd

from stocksage.config import ResolvedAppConfig
from stocksage.execution import BarSnapshot, OrderRequest, execute_fill
from stocksage.ingest.corp_actions import compute_adj_series
from stocksage.portfolio.construct import PlannedOrder, construct_orders
from stocksage.portfolio.risk import RiskState, evaluate_risk
from stocksage.portfolio.tax_lots import (
    FyTaxSummary,
    TaxLotLedger,
    compute_fy_capital_gains_tax,
    indian_fy_label,
)
from stocksage.quality import run_quality_gate
from stocksage.research.stats import PerformanceMetrics, compute_performance_metrics
from stocksage.signals.momentum import SignalSnapshot, compute_momentum_signals
from stocksage.signals.regime import RegimeSnapshot, compute_regime
from stocksage.universe.point_in_time import build_universe_pit

RankOverrideFn = Callable[[date, SignalSnapshot, pd.DataFrame], SignalSnapshot]


@dataclass(frozen=True, slots=True)
class BacktestResult:
    nav_daily: pd.DataFrame
    fills: pd.DataFrame
    tax_ledger: TaxLotLedger
    fy_taxes: list[FyTaxSummary]
    orders: list[PlannedOrder]
    regime_history: list[RegimeSnapshot]
    metrics: PerformanceMetrics
    config_hash: str
    data_hash: str


def _rebalance_dates(trade_dates: list[date], frequency: str) -> set[date]:
    """Identify completed month-end/quarter-end trading dates without mid-month truncation bias."""
    if not trade_dates:
        return set()
    by_ym: dict[tuple[int, int], date] = {}
    for d in trade_dates:
        by_ym[(d.year, d.month)] = d

    last_d = trade_dates[-1]
    # Only treat the final date's month as complete if it falls within the final 3 days of the calendar month.
    import calendar

    month_end_day = calendar.monthrange(last_d.year, last_d.month)[1]
    out_months = set(by_ym.keys())
    if (month_end_day - last_d.day) > 3:
        out_months.discard((last_d.year, last_d.month))

    if frequency == "monthly":
        return {by_ym[ym] for ym in out_months}
    if frequency == "quarterly":
        return {by_ym[ym] for ym in out_months if ym[1] in (3, 6, 9, 12)}
    raise ValueError(f"Unsupported rebalance frequency: {frequency}")


def run_backtest(
    *,
    bars_raw: pd.DataFrame,
    corp_actions: pd.DataFrame,
    index_levels: pd.DataFrame,
    cfg: ResolvedAppConfig,
    initial_capital: float = 1_000_000.0,
    start_date: date | None = None,
    end_date: date | None = None,
    sector_map: dict[str, str] | None = None,
    asm_gsm_by_date: dict[date, set[str]] | None = None,
    rank_override_fn: RankOverrideFn | None = None,
    run_quality_checks: bool = True,
    data_hash: str = "",
) -> BacktestResult:
    """Execute deterministic daily open/close backtest with FIFO taxes and circuit-lock fills.

    Guarantees strict causality: on session ``t``, only records with ``date <= t``
    are visible to corporate-action adjustment, universe selection, signal scoring,
    regime detection, and risk/order generation.
    """
    bars = bars_raw.copy()
    bars["date"] = pd.to_datetime(bars["date"]).dt.date
    if end_date is not None:
        bars = bars.loc[bars["date"] <= end_date].copy()
    bars = bars.sort_values(["date", "symbol"]).reset_index(drop=True)

    ca = corp_actions.copy() if not corp_actions.empty else pd.DataFrame(
        columns=["symbol", "ex_date", "type", "ratio", "amount", "source"]
    )
    if not ca.empty:
        ca["ex_date"] = pd.to_datetime(ca["ex_date"]).dt.date
        if end_date is not None:
            ca = ca.loc[ca["ex_date"] <= end_date].copy()

    idx = index_levels.copy()
    idx["date"] = pd.to_datetime(idx["date"]).dt.date
    if end_date is not None:
        idx = idx.loc[idx["date"] <= end_date].copy()

    all_dates = sorted(bars["date"].unique().tolist())
    if start_date is not None:
        eval_dates = [d for d in all_dates if d >= start_date]
    else:
        eval_dates = all_dates

    if not eval_dates:
        empty_nav = pd.DataFrame(columns=["date", "nav", "cash", "exposure", "drawdown"])
        return BacktestResult(
            nav_daily=empty_nav,
            fills=pd.DataFrame(),
            tax_ledger=TaxLotLedger(cfg.tax.capital_gains),
            fy_taxes=[],
            orders=[],
            regime_history=[],
            metrics=compute_performance_metrics(empty_nav),
            config_hash=cfg.canonical_hash(),
            data_hash=data_hash,
        )

    mom_cfg = cfg.strategy.strategy_momentum
    rebal_set = _rebalance_dates(eval_dates, mom_cfg.rebalance.frequency)
    bars_by_date: dict[date, pd.DataFrame] = {d: grp for d, grp in bars.groupby("date", sort=True)}
    ca_by_date: dict[date, pd.DataFrame] = (
        {d: grp for d, grp in ca.groupby("ex_date", sort=True)} if not ca.empty else {}
    )

    cash = float(initial_capital)
    tax_ledger = TaxLotLedger(cfg.tax.capital_gains)
    risk_state = RiskState(peak_nav=initial_capital)
    prior_trend = "ON"
    crash_until: date | None = None
    prior_universe_syms: set[str] = set()
    pending_orders: list[tuple[PlannedOrder, int]] = []  # (order, age_sessions)
    last_median_val: dict[str, float] = {}
    last_known_close: dict[str, float] = {}

    nav_rows: list[dict[str, object]] = []
    fill_rows: list[dict[str, object]] = []
    all_orders: list[PlannedOrder] = []
    regime_history: list[RegimeSnapshot] = []
    fy_taxes: list[FyTaxSummary] = []

    one_way_traded = 0.0
    stcl_cf = 0.0
    ltcl_cf = 0.0
    active_fy = indian_fy_label(eval_dates[0])
    fill_seq = 0

    daily_cash_after_tax_rate = (cfg.tax.cash_sleeve.annual_yield / 252.0) * (1.0 - cfg.tax.cash_sleeve.slab_rate)

    for t_idx, d in enumerate(eval_dates):
        today_raw = bars_by_date[d]
        today_map = {str(r.symbol): r for r in today_raw.itertuples(index=False)}

        # 0. FY boundary tax settlement (before session activity when FY rolls forward)
        cur_fy = indian_fy_label(d)
        if cur_fy != active_fy:
            fy_sum = compute_fy_capital_gains_tax(
                tax_ledger.realized_sales,
                fy=active_fy,
                cfg=cfg.tax.capital_gains,
                stcl_carryforward_in=stcl_cf,
                ltcl_carryforward_in=ltcl_cf,
            )
            fy_taxes.append(fy_sum)
            cash -= fy_sum.total_tax
            stcl_cf = fy_sum.stcl_carryforward_out
            ltcl_cf = fy_sum.ltcl_carryforward_out
            active_fy = cur_fy

        # 1. Apply corporate actions on ex-date to open lots (split/bonus qty + dividends)
        if d in ca_by_date:
            open_pos_before_ca = tax_ledger.open_positions()
            for ca_row in ca_by_date[d].itertuples(index=False):
                sym = str(ca_row.symbol)
                qty_held = open_pos_before_ca.get(sym, 0)
                if qty_held <= 0:
                    continue
                kind = str(ca_row.type).upper()
                if kind in ("SPLIT", "BONUS"):
                    tax_ledger.apply_corporate_action(symbol=sym, action_type=kind, ratio=float(ca_row.ratio))
                elif kind == "DIVIDEND" and float(ca_row.amount) > 0:
                    cash += qty_held * float(ca_row.amount) * (1.0 - cfg.tax.cash_sleeve.slab_rate)

        # 2. Idle cash sleeve yield on daily balance
        if cash > 0 and t_idx > 0:
            cash *= 1.0 + daily_cash_after_tax_rate

        # 3. Execute pending orders from t-1 at today's open
        next_pending: list[tuple[PlannedOrder, int]] = []
        sold_scrips_today: set[str] = set()
        # Execute SELLs before BUYs so sale proceeds replenish cash on rebalance opens.
        ordered_pending = sorted(pending_orders, key=lambda item: (0 if item[0].side == "SELL" else 1, item[0].symbol))

        for ord_req, age in ordered_pending:
            row = today_map.get(ord_req.symbol)
            if row is None:
                continue
            bar_snap = BarSnapshot(
                open=float(row.open),
                high=float(row.high),
                low=float(row.low),
                close=float(row.close),
                prev_close=float(row.prev_close) if pd.notna(row.prev_close) else None,
            )
            eff_order_type = "market_at_open" if age >= 1 else ord_req.order_type
            eff_limit = None if eff_order_type == "market_at_open" else ord_req.limit_price

            med_val = last_median_val.get(ord_req.symbol, max(float(row.value), 1.0))
            charge_dp = (ord_req.side == "SELL") and (ord_req.symbol not in sold_scrips_today)

            # Respect live cash constraint on BUY orders.
            qty_to_trade = ord_req.qty
            if ord_req.side == "BUY":
                max_afford = int(max(cash, 0.0) // (bar_snap.open * 1.02))
                qty_to_trade = min(qty_to_trade, max_afford)
                if qty_to_trade <= 0:
                    continue

            fill = execute_fill(
                order=OrderRequest(
                    symbol=ord_req.symbol,
                    side=ord_req.side,
                    qty=qty_to_trade,
                    order_type=eff_order_type,
                    limit_price=eff_limit,
                ),
                next_bar=bar_snap,
                median_value_60d=med_val,
                costs_cfg=cfg.costs,
                charge_dp=charge_dp,
            )

            if fill.status == "FILLED" and fill.fill_price is not None and fill.costs is not None:
                fill_seq += 1
                one_way_traded += fill.fill_price * fill.qty
                cash += fill.costs.net_cash_impact
                if ord_req.side == "BUY":
                    tax_ledger.add_buy(
                        symbol=ord_req.symbol,
                        buy_date=d,
                        qty=fill.qty,
                        price=fill.fill_price,
                        deductible_charges=fill.costs.deductible_charges,
                        stt=fill.costs.stt,
                        lot_id=f"lot-{fill_seq}",
                    )
                else:
                    sold_scrips_today.add(ord_req.symbol)
                    tax_ledger.sell_fifo(
                        symbol=ord_req.symbol,
                        sell_date=d,
                        qty=fill.qty,
                        price=fill.fill_price,
                        deductible_charges=fill.costs.deductible_charges,
                        stt=fill.costs.stt,
                    )
                fill_rows.append(
                    {
                        "fill_id": f"fill-{fill_seq}",
                        "date": d,
                        "symbol": ord_req.symbol,
                        "side": ord_req.side,
                        "qty": fill.qty,
                        "price": fill.fill_price,
                        "charges": fill.costs.total_charges,
                        "stt": fill.costs.stt,
                        "reason": ord_req.reason,
                    }
                )
            elif fill.status in ("NO_FILL", "DEFER") and age == 0:
                # §3.5: If unfilled on day 1, carry one day then go to market.
                next_pending.append((ord_req, 1))
            elif fill.status == "DEFER" and ord_req.side == "SELL":
                # §4.2: Lower-circuit sell continues deferring until exit clears.
                next_pending.append((ord_req, age + 1))

        # Update last known closes for mark-to-market of any temporarily suspended holdings
        for sym, r in today_map.items():
            last_known_close[sym] = float(r.close)

        held_qty = tax_ledger.open_positions()
        eq_value = sum(qty * last_known_close[s] for s, qty in held_qty.items() if s in last_known_close)
        nav = cash + eq_value
        exposure_actual = (eq_value / nav) if nav > 0 else 0.0

        # 4. Strictly causal close slice (date <= d) for quality, PIT universe, signals, and regime
        causal_raw = bars.loc[bars["date"] <= d]
        causal_ca = ca.loc[ca["ex_date"] <= d] if not ca.empty else ca
        causal_idx = idx.loc[idx["date"] <= d]

        exits_only = False
        if run_quality_checks:
            qrep = run_quality_gate(
                trade_date=d,
                bars_raw=causal_raw,
                corp_actions=causal_ca,
                index_levels=causal_idx,
                prior_universe_symbols=prior_universe_syms,
                cfg=cfg.base.quality,
            )
            exits_only = qrep.exits_only

        asm_today = asm_gsm_by_date.get(d, set()) if asm_gsm_by_date else None
        univ_df, med_map = build_universe_pit(
            trade_date=d,
            bars_raw=causal_raw,
            cfg=mom_cfg.universe,
            corp_actions=causal_ca,
            asm_gsm_symbols=asm_today,
        )
        last_median_val.update(med_map)
        eligible_syms = set(univ_df.loc[univ_df["eligible"] == True, "symbol"].astype(str))
        if eligible_syms:
            prior_universe_syms = eligible_syms

        causal_adj = compute_adj_series(causal_raw, causal_ca)
        sig_snap = compute_momentum_signals(
            trade_date=d,
            bars_raw=causal_raw,
            bars_adj=causal_adj,
            universe_pit_today=univ_df,
            score_cfg=mom_cfg.score,
            selection_cfg=mom_cfg.selection,
            extra_symbols=set(held_qty.keys()),
        )
        if rank_override_fn is not None:
            sig_snap = rank_override_fn(d, sig_snap, univ_df)

        regime_snap, crash_until = compute_regime(
            trade_date=d,
            index_levels=causal_idx,
            above_sma200_count=sig_snap.above_sma200_eligible_count,
            eligible_pool_count=sig_snap.eligible_pool_count,
            cfg=mom_cfg.overlay,
            prior_trend_state=prior_trend,
            crash_guard_until_date=crash_until,
        )
        prior_trend = regime_snap.trend_state
        regime_history.append(regime_snap)

        risk_eval = evaluate_risk(
            trade_date=d,
            nav=nav,
            base_exposure_e=regime_snap.exposure_E,
            trend_state=regime_snap.trend_state,
            held_symbols=set(held_qty.keys()),
            close_map=sig_snap.close_map,
            atr14_map=sig_snap.atr14_map,
            state=risk_state,
            cfg=mom_cfg.risk,
        )

        nav_rows.append(
            {
                "date": d,
                "nav": nav,
                "cash": cash,
                "exposure": exposure_actual,
                "drawdown": risk_eval.drawdown_pct,
            }
        )

        raw_close_map_today = {sym: float(r.close) for sym, r in today_map.items()}
        # 5. Generate next-open orders (only if not final session; still record orders on final session)
        new_orders = construct_orders(
            trade_date=d,
            nav=nav,
            cash=cash,
            held_qty=held_qty,
            held_lots=tax_ledger.open_lots_by_symbol(),
            signals=sig_snap,
            median_value_map=last_median_val,
            effective_exposure=risk_eval.effective_exposure,
            trend_state=regime_snap.trend_state,
            stop_triggered=risk_eval.stop_triggered_symbols,
            is_rebalance_day=(d in rebal_set),
            exits_only=exits_only,
            monthly_buy_frozen=risk_eval.monthly_buy_frozen,
            cfg=mom_cfg,
            sector_map=sector_map,
            raw_close_map=raw_close_map_today,
        )
        all_orders.extend(new_orders)
        # Merge any unfulfilled carry with today's fresh signals (fresh decisions supersede stale carry on same symbol)
        fresh_syms = {o.symbol for o in new_orders}
        carried = [item for item in next_pending if item[0].symbol not in fresh_syms]
        pending_orders = carried + [(o, 0) for o in new_orders]

    # Record final partial-FY tax summary so all realized gains are accounted for.
    final_fy_sum = compute_fy_capital_gains_tax(
        tax_ledger.realized_sales,
        fy=active_fy,
        cfg=cfg.tax.capital_gains,
        stcl_carryforward_in=stcl_cf,
        ltcl_carryforward_in=ltcl_cf,
    )
    fy_taxes.append(final_fy_sum)

    nav_df = pd.DataFrame(nav_rows)
    fills_df = pd.DataFrame(fill_rows)
    metrics = compute_performance_metrics(nav_df, one_way_traded_notional=one_way_traded)

    return BacktestResult(
        nav_daily=nav_df,
        fills=fills_df,
        tax_ledger=tax_ledger,
        fy_taxes=fy_taxes,
        orders=all_orders,
        regime_history=regime_history,
        metrics=metrics,
        config_hash=cfg.canonical_hash(),
        data_hash=data_hash,
    )
