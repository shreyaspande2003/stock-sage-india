"""Fail-closed nightly production pipeline and deterministic multi-session replay verifier (§6.4, §6.9)."""

from __future__ import annotations

import calendar
import subprocess
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

from stocksage.config import ResolvedAppConfig, load_config
from stocksage.data.lake import DuckDBLake
from stocksage.data.sqlite_store import SQLiteLedgerStore
from stocksage.execution import BarSnapshot, OrderRequest, execute_fill
from stocksage.ingest.corp_actions import compute_adj_series
from stocksage.ledger.chain import append_ledger_record, verify_ledger_chain
from stocksage.ledger.reconcile import positions_from_fills, record_fill
from stocksage.portfolio.construct import PlannedOrder, construct_orders
from stocksage.portfolio.risk import RiskState, evaluate_risk
from stocksage.quality.checks import QualityReport, run_quality_gate
from stocksage.report.html import ReportContext, write_html_report
from stocksage.report.telegram import format_daily_telegram_summary, send_telegram_alert
from stocksage.research.registry import load_registry
from stocksage.signals.momentum import compute_momentum_signals
from stocksage.signals.regime import RegimeSnapshot, compute_regime
from stocksage.universe.point_in_time import build_universe_pit


@dataclass(frozen=True, slots=True)
class NightlyRunResult:
    trade_date: date
    run_id: str
    quality: QualityReport
    regime: RegimeSnapshot
    nav: float
    cash: float
    effective_exposure: float
    orders: tuple[PlannedOrder, ...]
    report_path: Path
    telegram_text: str
    chain_hash: str


def _git_commit_short(repo_root: Path) -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repo_root,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return out or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _is_calendar_rebalance_day(d: date, available_dates: list[date], frequency: str) -> bool:
    if frequency == "quarterly" and d.month not in (3, 6, 9, 12):
        return False
    same_ym = [x for x in available_dates if x.year == d.year and x.month == d.month and x <= d]
    # Check if there is any weekday left in month after d.
    month_end = calendar.monthrange(d.year, d.month)[1]
    remaining_weekdays = [
        day for day in range(d.day + 1, month_end + 1) if date(d.year, d.month, day).weekday() < 5
    ]
    return bool(same_ym and not remaining_weekdays)


def _cash_from_fills(store: SQLiteLedgerStore, initial_capital: float, as_of_date: date) -> float:
    with store.connect() as con:
        rows = con.execute(
            "SELECT side, qty, price, charges FROM fills WHERE date <= ?",
            (as_of_date.isoformat(),),
        ).fetchall()
    cash = float(initial_capital)
    for r in rows:
        notional = int(r["qty"]) * float(r["price"])
        chg = float(r["charges"])
        if str(r["side"]) == "BUY":
            cash -= notional + chg
        else:
            cash += notional - chg
    return cash


def run_nightly_for_date(
    repo_root: str | Path,
    trade_date: date,
    *,
    cfg: ResolvedAppConfig | None = None,
    initial_capital: float = 1_000_000.0,
    is_rebalance_override: bool | None = None,
    risk_state: RiskState | None = None,
    prior_trend_state: str | None = None,
    crash_guard_until_date: date | None = None,
    asm_gsm_symbols: set[str] | None = None,
    sector_map: dict[str, str] | None = None,
    second_source: pd.DataFrame | None = None,
    send_telegram: bool = False,
    cash_override: float | None = None,
    run_quality_checks: bool = True,
) -> NightlyRunResult:
    """Execute one fail-closed nightly EOD evaluation on persisted lake & SQLite state."""
    root = Path(repo_root).resolve()
    app_cfg = cfg or load_config(root)
    lake = DuckDBLake(root / app_cfg.base.paths.lake_dir)
    store = SQLiteLedgerStore(root / app_cfg.base.paths.sqlite_path)
    mom_cfg = app_cfg.strategy.strategy_momentum

    bars_all = lake.read_df("bars_raw")
    ca_all = lake.read_df("corp_actions")
    idx_all = lake.read_df("index_levels")

    # Strictly causal filter (date <= trade_date)
    if not bars_all.empty:
        bars_all["date"] = pd.to_datetime(bars_all["date"]).dt.date
        bars_causal = bars_all.loc[bars_all["date"] <= trade_date].copy()
    else:
        bars_causal = bars_all

    if not ca_all.empty:
        ca_all["ex_date"] = pd.to_datetime(ca_all["ex_date"]).dt.date
        ca_causal = ca_all.loc[ca_all["ex_date"] <= trade_date].copy()
    else:
        ca_causal = ca_all

    if not idx_all.empty:
        idx_all["date"] = pd.to_datetime(idx_all["date"]).dt.date
        idx_causal = idx_all.loc[idx_all["date"] <= trade_date].copy()
    else:
        idx_causal = idx_all

    # Prior eligible universe from lake before trade_date (for coverage gate)
    prior_univ_df = lake.read_df("universe_pit")
    prior_syms: set[str] = set()
    if not prior_univ_df.empty:
        prior_univ_df["date"] = pd.to_datetime(prior_univ_df["date"]).dt.date
        earlier = prior_univ_df.loc[prior_univ_df["date"] < trade_date]
        if not earlier.empty:
            latest_d = earlier["date"].max()
            prior_syms = set(
                earlier.loc[(earlier["date"] == latest_d) & (earlier["eligible"] == True), "symbol"].astype(str)
            )

    if run_quality_checks:
        qrep = run_quality_gate(
            trade_date=trade_date,
            bars_raw=bars_causal,
            corp_actions=ca_causal,
            index_levels=idx_causal,
            prior_universe_symbols=prior_syms,
            cfg=app_cfg.base.quality,
            second_source=second_source,
        )
    else:
        from stocksage.quality.checks import CheckResult

        qrep = QualityReport(trade_date, True, False, (CheckResult("quality_skipped", True, "Skipped in config"),))

    univ_df, med_map = build_universe_pit(
        trade_date=trade_date,
        bars_raw=bars_causal,
        cfg=mom_cfg.universe,
        corp_actions=ca_causal,
        asm_gsm_symbols=asm_gsm_symbols,
    )
    if not univ_df.empty:
        lake.upsert("universe_pit", univ_df)

    held_qty, tax_ledger = positions_from_fills(store, as_of_date=trade_date, cg_cfg=app_cfg.tax.capital_gains)
    # Apply historical splits/bonuses that happened strictly AFTER lot buy_date and <= trade_date
    if not ca_causal.empty:
        for sym, lots in tax_ledger.open_lots_by_symbol().items():
            sym_cas = ca_causal.loc[ca_causal["symbol"] == sym].sort_values("ex_date")
            earliest_lot = min(lot.buy_date for lot in lots)
            for ca_row in sym_cas.itertuples(index=False):
                if ca_row.ex_date > earliest_lot and str(ca_row.type).upper() in ("SPLIT", "BONUS"):
                    tax_ledger.apply_corporate_action(symbol=sym, action_type=str(ca_row.type), ratio=float(ca_row.ratio))
        held_qty = tax_ledger.open_positions()

    bars_adj = compute_adj_series(bars_causal, ca_causal)
    if not bars_adj.empty:
        lake.replace("bars_adj", bars_adj)

    sig_snap = compute_momentum_signals(
        trade_date=trade_date,
        bars_raw=bars_causal,
        bars_adj=bars_adj,
        universe_pit_today=univ_df,
        score_cfg=mom_cfg.score,
        selection_cfg=mom_cfg.selection,
        extra_symbols=set(held_qty.keys()),
    )
    if not sig_snap.signals.empty:
        lake.upsert("signals", sig_snap.signals)

    # Recover prior trend_state from lake if omitted
    trend_prev = prior_trend_state
    prior_exposure_val: float | None = None
    reg_df = lake.read_df("regime")
    if not reg_df.empty:
        reg_df["date"] = pd.to_datetime(reg_df["date"]).dt.date
        earlier_reg = reg_df.loc[reg_df["date"] < trade_date].sort_values("date")
        if not earlier_reg.empty:
            if trend_prev is None:
                trend_prev = str(earlier_reg.iloc[-1]["trend_state"])
            prior_exposure_val = float(earlier_reg.iloc[-1]["exposure_E"])

    regime_snap, _ = compute_regime(
        trade_date=trade_date,
        index_levels=idx_causal,
        above_sma200_count=sig_snap.above_sma200_eligible_count,
        eligible_pool_count=sig_snap.eligible_pool_count,
        cfg=mom_cfg.overlay,
        prior_trend_state=trend_prev or "ON",
        crash_guard_until_date=crash_guard_until_date,
    )
    lake.upsert(
        "regime",
        pd.DataFrame(
            [
                {
                    "date": regime_snap.date,
                    "trend_state": regime_snap.trend_state,
                    "breadth": regime_snap.breadth,
                    "exposure_E": regime_snap.exposure_E,
                    "crash_guard": regime_snap.crash_guard,
                }
            ]
        ),
    )

    today_raw = bars_causal.loc[bars_causal["date"] == trade_date] if not bars_causal.empty else bars_causal
    raw_close_map = {str(r.symbol): float(r.close) for r in today_raw.itertuples(index=False)}
    # Fallback mark-to-market close from latest bar if symbol missing on stale/bad day
    if not bars_causal.empty:
        for sym in held_qty:
            if sym not in raw_close_map:
                sub = bars_causal.loc[bars_causal["symbol"] == sym].sort_values("date")
                if not sub.empty:
                    raw_close_map[sym] = float(sub.iloc[-1]["close"])

    cash = cash_override if cash_override is not None else _cash_from_fills(store, initial_capital, trade_date)
    eq_val = sum(qty * raw_close_map.get(sym, 0.0) for sym, qty in held_qty.items())
    nav = cash + eq_val

    rstate = risk_state or _load_risk_state_from_db(store, initial_capital, trade_date)
    risk_eval = evaluate_risk(
        trade_date=trade_date,
        nav=nav,
        base_exposure_e=regime_snap.exposure_E,
        trend_state=regime_snap.trend_state,
        held_symbols=set(held_qty.keys()),
        close_map=sig_snap.close_map,
        atr14_map=sig_snap.atr14_map,
        state=rstate,
        cfg=mom_cfg.risk,
    )

    avail_dates = sorted(bars_causal["date"].unique().tolist()) if not bars_causal.empty else [trade_date]
    rebal_today = (
        is_rebalance_override
        if is_rebalance_override is not None
        else _is_calendar_rebalance_day(trade_date, avail_dates, mom_cfg.rebalance.frequency)
    )

    orders = construct_orders(
        trade_date=trade_date,
        nav=nav,
        cash=cash,
        held_qty=held_qty,
        held_lots=tax_ledger.open_lots_by_symbol(),
        signals=sig_snap,
        median_value_map=med_map,
        effective_exposure=risk_eval.effective_exposure,
        trend_state=regime_snap.trend_state,
        stop_triggered=risk_eval.stop_triggered_symbols,
        is_rebalance_day=rebal_today,
        exits_only=qrep.exits_only,
        monthly_buy_frozen=risk_eval.monthly_buy_frozen,
        cfg=mom_cfg,
        sector_map=sector_map,
        raw_close_map=raw_close_map,
    )

    preview_orders = (
        orders
        if rebal_today
        else construct_orders(
            trade_date=trade_date,
            nav=nav,
            cash=cash,
            held_qty=held_qty,
            held_lots=tax_ledger.open_lots_by_symbol(),
            signals=sig_snap,
            median_value_map=med_map,
            effective_exposure=risk_eval.effective_exposure,
            trend_state=regime_snap.trend_state,
            stop_triggered=risk_eval.stop_triggered_symbols,
            is_rebalance_day=True,
            exits_only=qrep.exits_only,
            monthly_buy_frozen=risk_eval.monthly_buy_frozen,
            cfg=mom_cfg,
            sector_map=sector_map,
            raw_close_map=raw_close_map,
        )
    )

    # Persist order_sheet and nav_daily idempotently for trade_date
    with store.connect() as con:
        con.execute("DELETE FROM order_sheet WHERE date = ?", (trade_date.isoformat(),))
        for o in orders:
            con.execute(
                """
                INSERT INTO order_sheet (date, symbol, side, qty, order_type, limit_price, reason, stop_level)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (o.date.isoformat(), o.symbol, o.side, o.qty, o.order_type, o.limit_price, o.reason, o.stop_level),
            )
        con.execute(
            """
            INSERT OR REPLACE INTO nav_daily (date, nav, cash, exposure, drawdown)
            VALUES (?, ?, ?, ?, ?)
            """,
            (trade_date.isoformat(), nav, cash, (eq_val / nav) if nav > 0 else 0.0, risk_eval.drawdown_pct),
        )

    run_id = f"nightly-{trade_date.isoformat()}"
    cfg_hash = app_cfg.canonical_hash()
    d_hash = lake.snapshot_hash()
    git_sha = _git_commit_short(root)
    payload = {
        "trade_date": trade_date.isoformat(),
        "quality_passed": qrep.passed,
        "exits_only": qrep.exits_only,
        "regime": {
            "trend_state": regime_snap.trend_state,
            "breadth": round(regime_snap.breadth, 4),
            "exposure_E": regime_snap.exposure_E,
        },
        "nav": round(nav, 2),
        "orders": [
            {"symbol": o.symbol, "side": o.side, "qty": o.qty, "limit_price": o.limit_price, "reason": o.reason}
            for o in orders
        ],
    }
    entry = append_ledger_record(
        store,
        run_id=run_id,
        git_commit=git_sha,
        config_hash=cfg_hash,
        data_hash=d_hash,
        status="EXITS_ONLY" if qrep.exits_only else "OK",
        payload=payload,
        jsonl_backup_path=root / app_cfg.base.paths.sqlite_path.parent / "ledger_chain.jsonl",
    )

    chain_status = verify_ledger_chain(
        store,
        jsonl_backup_path=root / app_cfg.base.paths.sqlite_path.parent / "ledger_chain.jsonl",
    )
    reg_data = load_registry(root / "research/registry.yaml")
    recent_runs = _fetch_recent_runs(store)

    ctx = ReportContext(
        trade_date=trade_date,
        run_id=run_id,
        git_commit=git_sha,
        config_hash=cfg_hash,
        data_hash=d_hash,
        nav=nav,
        cash=cash,
        drawdown_pct=risk_eval.drawdown_pct,
        effective_exposure=risk_eval.effective_exposure,
        kill_switch_active=risk_eval.kill_switch_active,
        monthly_buy_frozen=risk_eval.monthly_buy_frozen,
        quality=qrep,
        regime=regime_snap,
        orders=tuple(orders),
        preview_orders=tuple(preview_orders),
        open_lots=tuple(tax_ledger.open_lots()),
        close_map=raw_close_map,
        chain_status=chain_status,
        trial_count=len(reg_data.get("trials", [])),
        recent_runs=tuple(recent_runs),
        ltcg_holding_days=app_cfg.tax.capital_gains.ltcg_holding_days,
    )
    reports_dir = root / app_cfg.base.paths.reports_dir
    report_path = write_html_report(ctx, reports_dir / f"{trade_date.isoformat()}.html")
    write_html_report(ctx, reports_dir / "latest.html")

    tg_text = format_daily_telegram_summary(
        trade_date=trade_date,
        nav=nav,
        drawdown_pct=risk_eval.drawdown_pct,
        effective_exposure=risk_eval.effective_exposure,
        quality=qrep,
        regime=regime_snap,
        orders=tuple(orders),
        prior_exposure=prior_exposure_val,
        kill_switch_active=risk_eval.kill_switch_active,
    )
    if send_telegram:
        send_telegram_alert(tg_text)

    return NightlyRunResult(
        trade_date=trade_date,
        run_id=run_id,
        quality=qrep,
        regime=regime_snap,
        nav=nav,
        cash=cash,
        effective_exposure=risk_eval.effective_exposure,
        orders=tuple(orders),
        report_path=report_path,
        telegram_text=tg_text,
        chain_hash=entry.chain_hash,
    )


def _load_risk_state_from_db(store: SQLiteLedgerStore, initial_capital: float, trade_date: date) -> RiskState:
    with store.connect() as con:
        rows = con.execute(
            "SELECT date, nav FROM nav_daily WHERE date < ? ORDER BY date ASC",
            (trade_date.isoformat(),),
        ).fetchall()
    peak = initial_capital
    for r in rows:
        peak = max(peak, float(r["nav"]))
    return RiskState(peak_nav=peak)


def _fetch_recent_runs(store: SQLiteLedgerStore, limit: int = 10) -> list[dict[str, str]]:
    with store.connect() as con:
        rows = con.execute(
            "SELECT run_id, status, config_hash, data_hash, finished FROM runs ORDER BY rowid DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def replay_nightly_sessions(
    repo_root: str | Path,
    *,
    session_dates: list[date],
    rebalance_dates: set[date],
    cfg: ResolvedAppConfig,
    initial_capital: float = 1_000_000.0,
) -> tuple[dict[str, int], list[dict[str, object]]]:
    """Run ``run_nightly_for_date`` step-by-step across sessions and simulate open fills (§6.9)."""
    root = Path(repo_root).resolve()
    lake = DuckDBLake(root / cfg.base.paths.lake_dir)
    store = SQLiteLedgerStore(root / cfg.base.paths.sqlite_path)
    bars_all = lake.read_df("bars_raw")
    bars_all["date"] = pd.to_datetime(bars_all["date"]).dt.date
    bars_by_date = {d: grp for d, grp in bars_all.groupby("date")}

    risk_state = RiskState(peak_nav=initial_capital)
    cash = float(initial_capital)
    daily_cash_ret = (cfg.tax.cash_sleeve.annual_yield / 252.0) * (1.0 - cfg.tax.cash_sleeve.slab_rate)
    pending: list[tuple[PlannedOrder, int]] = []
    prior_trend = "ON"
    crash_until: date | None = None
    last_med_val: dict[str, float] = {}
    nav_records: list[dict[str, object]] = []

    for idx_i, d in enumerate(session_dates):
        if cash > 0 and idx_i > 0:
            cash *= 1.0 + daily_cash_ret

        today_df = bars_by_date[d]
        today_map = {str(r.symbol): r for r in today_df.itertuples(index=False)}
        sold_today: set[str] = set()
        next_pending: list[tuple[PlannedOrder, int]] = []

        for ord_req, age in sorted(pending, key=lambda x: (0 if x[0].side == "SELL" else 1, x[0].symbol)):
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
            eff_type = "market_at_open" if age >= 1 else ord_req.order_type
            eff_lim = None if eff_type == "market_at_open" else ord_req.limit_price
            qty_trade = ord_req.qty
            if ord_req.side == "BUY":
                qty_trade = min(qty_trade, int(max(cash, 0.0) // (bar_snap.open * 1.02)))
                if qty_trade <= 0:
                    continue
            med_val = last_med_val.get(ord_req.symbol, max(float(row.value), 1.0))
            fill = execute_fill(
                order=OrderRequest(ord_req.symbol, ord_req.side, qty_trade, eff_type, eff_lim),
                next_bar=bar_snap,
                median_value_60d=med_val,
                costs_cfg=cfg.costs,
                charge_dp=(ord_req.side == "SELL") and (ord_req.symbol not in sold_today),
            )
            if fill.status == "FILLED" and fill.fill_price is not None and fill.costs is not None:
                cash += fill.costs.net_cash_impact
                if ord_req.side == "SELL":
                    sold_today.add(ord_req.symbol)
                record_fill(
                    store,
                    fill_date=d,
                    symbol=ord_req.symbol,
                    side=ord_req.side,
                    qty=fill.qty,
                    price=fill.fill_price,
                    charges=fill.costs.total_charges,
                    stt=fill.costs.stt,
                    source="replay",
                )
            elif fill.status in ("NO_FILL", "DEFER") and age == 0:
                next_pending.append((ord_req, 1))
            elif fill.status == "DEFER" and ord_req.side == "SELL":
                next_pending.append((ord_req, age + 1))

        # Rebuild median_value map strictly up to d before running nightly
        _, med_today = build_universe_pit(
            trade_date=d,
            bars_raw=bars_all.loc[bars_all["date"] <= d],
            cfg=cfg.strategy.strategy_momentum.universe,
        )
        last_med_val.update(med_today)

        res = run_nightly_for_date(
            root,
            d,
            cfg=cfg,
            initial_capital=initial_capital,
            is_rebalance_override=(d in rebalance_dates),
            risk_state=risk_state,
            prior_trend_state=prior_trend,
            crash_guard_until_date=crash_until,
            cash_override=cash,
            run_quality_checks=False,
        )
        prior_trend = res.regime.trend_state
        nav_records.append({"date": d, "nav": res.nav, "cash": res.cash, "exposure_E": res.effective_exposure})
        fresh_syms = {o.symbol for o in res.orders}
        pending = [p for p in next_pending if p[0].symbol not in fresh_syms] + [(o, 0) for o in res.orders]

    final_pos, _ = positions_from_fills(store, cg_cfg=cfg.tax.capital_gains)
    return final_pos, nav_records
