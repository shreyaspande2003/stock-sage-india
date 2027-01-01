"""Property-based tests for quality-gate causality, cost monotonicity, and FIFO conservation."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pandas as pd
from hypothesis import given, settings
from hypothesis import strategies as st

from stocksage.config import QualityConfig, load_config
from stocksage.execution import compute_trade_costs, impact_bps
from stocksage.portfolio import TaxLotLedger
from stocksage.quality import run_quality_gate
from stocksage.research import generate_synthetic_market, run_backtest

REPO_ROOT = Path(__file__).resolve().parents[2]


@given(
    future_close=st.floats(min_value=1.0, max_value=1_000_000.0, allow_nan=False, allow_infinity=False),
    future_vol=st.integers(min_value=0, max_value=50_000_000),
)
@settings(max_examples=30, deadline=None)
def test_quality_gate_causality_invariant_to_future_data(future_close: float, future_vol: int) -> None:
    """Scrambling or injecting future bars/actions (> T) must never alter quality gate output for T."""
    t_prev = date(2026, 12, 29)
    t_curr = date(2026, 12, 30)
    t_next = date(2026, 12, 31)

    base_bars = pd.DataFrame(
        [
            {
                "symbol": "TCS",
                "date": t_prev,
                "open": 4000.0,
                "high": 4050.0,
                "low": 3990.0,
                "close": 4020.0,
                "prev_close": 4000.0,
                "volume": 500_000,
                "value": 2e9,
                "series": "EQ",
                "isin": "INE467B01029",
                "source": "nse_udiff",
                "file_hash": "h1",
            },
            {
                "symbol": "TCS",
                "date": t_curr,
                "open": 4025.0,
                "high": 4060.0,
                "low": 4010.0,
                "close": 4040.0,
                "prev_close": 4020.0,
                "volume": 450_000,
                "value": 1.8e9,
                "series": "EQ",
                "isin": "INE467B01029",
                "source": "nse_udiff",
                "file_hash": "h2",
            },
        ]
    )
    future_row = pd.DataFrame(
        [
            {
                "symbol": "TCS",
                "date": t_next,
                "open": future_close,
                "high": future_close * 1.1,
                "low": max(0.5, future_close * 0.9),
                "close": future_close,
                "prev_close": 4040.0,
                "volume": future_vol,
                "value": future_close * future_vol,
                "series": "EQ",
                "isin": "INE467B01029",
                "source": "nse_udiff",
                "file_hash": "h3",
            }
        ]
    )
    index_levels = pd.DataFrame(
        [
            {"index": "NIFTY_500", "date": t_curr, "level": 24000.0, "is_total_return": True},
            {"index": "NIFTY_500", "date": t_next, "level": 99999.0, "is_total_return": True},
        ]
    )
    empty_actions = pd.DataFrame(columns=["symbol", "ex_date", "type", "ratio", "amount", "source"])
    qcfg = QualityConfig()

    rep_without_future = run_quality_gate(
        trade_date=t_curr,
        bars_raw=base_bars,
        corp_actions=empty_actions,
        index_levels=index_levels.iloc[:1],
        prior_universe_symbols={"TCS"},
        cfg=qcfg,
    )
    rep_with_future = run_quality_gate(
        trade_date=t_curr,
        bars_raw=pd.concat([base_bars, future_row], ignore_index=True),
        corp_actions=empty_actions,
        index_levels=index_levels,
        prior_universe_symbols={"TCS"},
        cfg=qcfg,
    )
    assert rep_without_future == rep_with_future


@given(
    order_value=st.floats(min_value=1.0, max_value=1e9, allow_nan=False, allow_infinity=False),
    median_value=st.floats(min_value=1.0, max_value=1e10, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=50, deadline=None)
def test_impact_and_costs_stay_bounded_and_nonnegative(order_value: float, median_value: float) -> None:
    cfg = load_config(REPO_ROOT).costs
    bps = impact_bps(order_value, median_value, cfg.impact)
    assert cfg.impact.base_bps <= bps <= cfg.impact.cap_bps

    buy = compute_trade_costs(side="BUY", notional=order_value, cfg=cfg)
    sell = compute_trade_costs(side="SELL", notional=order_value, cfg=cfg)
    assert buy.total_charges >= buy.stt >= 0.0
    assert sell.total_charges >= sell.stt >= 0.0
    assert sell.stamp_duty == 0.0


@given(
    qtys=st.lists(st.integers(min_value=1, max_value=500), min_size=1, max_size=8),
    sell_fractions=st.lists(st.floats(min_value=0.05, max_value=0.9), min_size=1, max_size=5),
)
@settings(max_examples=30, deadline=None)
def test_fifo_share_conservation_property(qtys: list[int], sell_fractions: list[float]) -> None:
    ledger = TaxLotLedger()
    d = date(2025, 1, 1)
    bought_total = 0
    for idx, q in enumerate(qtys):
        ledger.add_buy(symbol="SBIN", buy_date=d + timedelta(days=idx * 10), qty=q, price=800.0 + idx)
        bought_total += q

    sold_total = 0
    sell_day = d + timedelta(days=400)
    for idx, frac in enumerate(sell_fractions):
        avail = ledger.open_positions().get("SBIN", 0)
        if avail <= 0:
            break
        sell_q = max(1, int(avail * frac))
        ledger.sell_fifo(symbol="SBIN", sell_date=sell_day + timedelta(days=idx), qty=sell_q, price=900.0)
        sold_total += sell_q

    assert ledger.open_positions().get("SBIN", 0) == bought_total - sold_total


def test_backtest_lookahead_invariance_scrambled_future() -> None:
    """Scrambling all prices and volumes strictly after date T keeps outputs <= T bit-identical (§4.5, §6.9)."""
    cfg = load_config(REPO_ROOT)
    mom = cfg.strategy.strategy_momentum
    cfg = cfg.model_copy(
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

    bars, ca, idx = generate_synthetic_market(mode="planted_momentum", n_symbols=20, n_sessions=300, seed=55)
    dates = sorted(bars["date"].unique().tolist())
    start_d = dates[258]
    cutoff_d = dates[285]

    base_res = run_backtest(
        bars_raw=bars.loc[bars["date"] <= cutoff_d].copy(),
        corp_actions=ca,
        index_levels=idx.loc[idx["date"] <= cutoff_d].copy(),
        cfg=cfg,
        start_date=start_d,
        end_date=cutoff_d,
        run_quality_checks=False,
    )

    # Scramble all data strictly AFTER cutoff_d (massive crashes & 10x spikes + index collapse)
    scrambled_bars = bars.copy()
    future_mask = scrambled_bars["date"] > cutoff_d
    scrambled_bars.loc[future_mask, "close"] *= 5.0
    scrambled_bars.loc[future_mask, "open"] *= 0.2
    scrambled_bars.loc[future_mask, "volume"] = 1

    scrambled_idx = idx.copy()
    scrambled_idx.loc[scrambled_idx["date"] > cutoff_d, "level"] = 100.0

    # Inject future corporate actions > cutoff_d too
    future_ca = pd.DataFrame(
        [{"symbol": "SYM000", "ex_date": dates[290], "type": "SPLIT", "ratio": 10.0, "amount": 0.0, "source": "evil"}]
    )

    full_res = run_backtest(
        bars_raw=scrambled_bars,
        corp_actions=future_ca,
        index_levels=scrambled_idx,
        cfg=cfg,
        start_date=start_d,
        end_date=None,
        run_quality_checks=False,
    )

    nav_base = base_res.nav_daily.reset_index(drop=True)
    nav_full = full_res.nav_daily.loc[full_res.nav_daily["date"] <= cutoff_d].reset_index(drop=True)
    assert nav_base.equals(nav_full)

    orders_base = [o for o in base_res.orders if o.date <= cutoff_d]
    orders_full = [o for o in full_res.orders if o.date <= cutoff_d]
    assert orders_base == orders_full
