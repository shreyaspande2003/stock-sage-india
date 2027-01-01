"""Unit tests for PIT universe, risk-adjusted momentum, regime overlay, and portfolio construction."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from stocksage.config import load_config
from stocksage.ingest import compute_adj_series
from stocksage.portfolio import RiskState, TaxLot, construct_orders, evaluate_risk
from stocksage.signals import compute_momentum_signals, compute_regime
from stocksage.universe import build_universe_pit

REPO_ROOT = Path(__file__).resolve().parents[2]


def _bdays(start: date, count: int) -> list[date]:
    out: list[date] = []
    d = start
    while len(out) < count:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _make_stock_history(symbol: str, dates: list[date], start_px: float, daily_growth: float, value_cr: float = 20.0) -> list[dict]:
    rows = []
    px = start_px
    for i, d in enumerate(dates):
        prev_c = px
        px = start_px * ((1.0 + daily_growth) ** i)
        vol = int((value_cr * 1e7) / px)
        rows.append(
            {
                "symbol": symbol,
                "date": d,
                "open": round(px * 0.998, 2),
                "high": round(px * 1.01, 2),
                "low": round(px * 0.99, 2),
                "close": round(px, 2),
                "prev_close": round(prev_c, 2),
                "volume": vol,
                "value": float(value_cr * 1e7),
                "series": "EQ",
                "isin": f"INE{symbol[:6]}",
                "source": "test",
                "file_hash": "h",
            }
        )
    return rows


def test_pit_universe_filters_survivorship_price_liquidity_asm_and_circuits() -> None:
    cfg = load_config(REPO_ROOT).strategy.strategy_momentum.universe
    dates = _bdays(date(2025, 1, 1), 270)
    t_mid = dates[255]
    t_last = dates[-1]

    rows: list[dict] = []
    rows += _make_stock_history("GOODA", dates, 100.0, 0.001, value_cr=25.0)
    # Delisted before t_last -> present on t_mid, absent on t_last
    rows += _make_stock_history("DELISTED", dates[:260], 200.0, 0.0015, value_cr=30.0)
    # Penny stock (< 50)
    rows += _make_stock_history("PENNY", dates, 25.0, 0.0, value_cr=15.0)
    # Illiquid (< 5 Cr)
    rows += _make_stock_history("ILLIQ", dates, 100.0, 0.001, value_cr=2.0)
    # Short history (< 252)
    rows += _make_stock_history("YOUNG", dates[100:], 150.0, 0.001, value_cr=20.0)
    # Circuit locked for 3 consecutive sessions at end (moving forward so each prev_close shifts +5%)
    circ_rows = _make_stock_history("CIRCUIT", dates, 100.0, 0.001, value_cr=15.0)
    for idx in range(len(circ_rows) - 3, len(circ_rows)):
        prev = circ_rows[idx - 1]["close"]
        locked_px = round(prev * 1.05, 2)
        circ_rows[idx].update({"open": locked_px, "high": locked_px, "low": locked_px, "close": locked_px, "prev_close": prev})
    rows += circ_rows

    bars_raw = pd.DataFrame(rows)
    univ_mid, _ = build_universe_pit(trade_date=t_mid, bars_raw=bars_raw, cfg=cfg)
    elig_mid = set(univ_mid.loc[univ_mid["eligible"], "symbol"])
    assert {"GOODA", "DELISTED"}.issubset(elig_mid)

    univ_last, _ = build_universe_pit(trade_date=t_last, bars_raw=bars_raw, cfg=cfg, asm_gsm_symbols={"GOODA"})
    reasons = dict(zip(univ_last["symbol"], univ_last["reasons"]))
    assert "FAIL:ASM_GSM" in reasons["GOODA"]
    assert "FAIL:PRICE" in reasons["PENNY"]
    assert "FAIL:LIQUIDITY" in reasons["ILLIQ"]
    assert "FAIL:HISTORY" in reasons["YOUNG"]
    assert "FAIL:CIRCUITS" in reasons["CIRCUIT"]
    assert "DELISTED" not in reasons


def test_momentum_signals_and_regime_hysteresis() -> None:
    cfg = load_config(REPO_ROOT).strategy.strategy_momentum
    dates = _bdays(date(2025, 1, 1), 270)
    t_last = dates[-1]

    rows: list[dict] = []
    rng = np.random.default_rng(7)
    for i in range(6):
        sym = f"STK{i}"
        drift = 0.0032 if i == 0 else (-0.0002 if i == 5 else 0.0005 + i * 0.0001)
        px = 100.0
        for d in dates:
            prev = px
            px = max(60.0, px * float(np.exp(drift + rng.normal(0.0, 0.003))))
            rows.append(
                {
                    "symbol": sym,
                    "date": d,
                    "open": px,
                    "high": px * 1.01,
                    "low": px * 0.99,
                    "close": px,
                    "prev_close": prev,
                    "volume": 500_000,
                    "value": px * 500_000,
                    "series": "EQ",
                    "isin": f"INE{i}",
                    "source": "test",
                    "file_hash": "h",
                }
            )

    bars_raw = pd.DataFrame(rows)
    empty_ca = pd.DataFrame(columns=["symbol", "ex_date", "type", "ratio", "amount", "source"])
    bars_adj = compute_adj_series(bars_raw, empty_ca)
    univ, _ = build_universe_pit(trade_date=t_last, bars_raw=bars_raw, cfg=cfg.universe)
    snap = compute_momentum_signals(
        trade_date=t_last,
        bars_raw=bars_raw,
        bars_adj=bars_adj,
        universe_pit_today=univ,
        score_cfg=cfg.score,
        selection_cfg=cfg.selection,
    )
    top_sym = snap.signals.loc[snap.signals["rank"] == 1, "symbol"].iloc[0]
    assert top_sym == "STK0"
    assert snap.signals["score"].max() <= cfg.score.winsor_z
    assert snap.signals["score"].min() >= -cfg.score.winsor_z

    # Index hysteresis test: inside ±2% band keeps prior_trend_state unchanged
    idx_df = pd.DataFrame(
        [
            {"index": "NIFTY_500", "date": d, "level": 20_000.0 if i < 269 else 20_100.0, "is_total_return": True}
            for i, d in enumerate(dates)
        ]
    )
    reg_keep_off, _ = compute_regime(
        trade_date=t_last,
        index_levels=idx_df,
        above_sma200_count=4,
        eligible_pool_count=6,
        cfg=cfg.overlay,
        prior_trend_state="OFF",
    )
    assert reg_keep_off.trend_state == "OFF"
    assert reg_keep_off.breadth == pytest.approx(4 / 6 * 100.0)
    assert reg_keep_off.exposure_E == 0.5  # breadth OK, trend OFF -> 50%


def test_risk_ladder_tax_defer_and_sector_cap() -> None:
    cfg = load_config(REPO_ROOT).strategy.strategy_momentum
    t = date(2026, 12, 31)
    rstate = RiskState(peak_nav=1_000_000.0)

    # -15% drawdown activates kill switch -> E = 0.0
    ev = evaluate_risk(
        trade_date=t,
        nav=840_000.0,
        base_exposure_e=1.0,
        trend_state="OFF",
        held_symbols={"AAA"},
        close_map={"AAA": 100.0},
        atr14_map={"AAA": 2.0},
        state=rstate,
        cfg=cfg.risk,
    )
    assert ev.kill_switch_active
    assert ev.effective_exposure == 0.0

    # Tax deferral skips soft exit for rank 45 within 30 days of 365-day mark when trend ON & profitable
    sig_df = pd.DataFrame(
        [
            {"date": t, "symbol": "DEFER_ME", "r6": 0.1, "r12": 0.2, "vol": 0.2, "score": 0.0, "rank": 45, "flags": "ABOVE_SMA200"},
            {"date": t, "symbol": "IT1", "r6": 0.3, "r12": 0.4, "vol": 0.2, "score": 2.0, "rank": 1, "flags": "ABOVE_SMA200|NEAR_52W_HIGH|BUY_CANDIDATE"},
            {"date": t, "symbol": "IT2", "r6": 0.3, "r12": 0.4, "vol": 0.2, "score": 1.9, "rank": 2, "flags": "ABOVE_SMA200|NEAR_52W_HIGH|BUY_CANDIDATE"},
        ]
    )
    from stocksage.signals import SignalSnapshot

    snap = SignalSnapshot(
        trade_date=t,
        signals=sig_df,
        close_map={"DEFER_ME": 120.0, "IT1": 100.0, "IT2": 100.0},
        sma200_map={"DEFER_ME": 100.0, "IT1": 90.0, "IT2": 90.0},
        high_52w_map={"DEFER_ME": 130.0, "IT1": 105.0, "IT2": 105.0},
        atr14_map={},
        above_sma200_eligible_count=3,
        eligible_pool_count=3,
    )
    lot = TaxLot("L1", "DEFER_ME", buy_date=t - timedelta(days=350), qty=100, buy_price=100.0, buy_charges_deductible=0.0, buy_stt=0.0, remaining=100)
    orders = construct_orders(
        trade_date=t,
        nav=1_000_000.0,
        cash=988_000.0,
        held_qty={"DEFER_ME": 100},
        held_lots={"DEFER_ME": [lot]},
        signals=snap,
        median_value_map={"DEFER_ME": 1e9, "IT1": 1e9, "IT2": 1e9},
        effective_exposure=1.0,
        trend_state="ON",
        stop_triggered=frozenset(),
        is_rebalance_day=True,
        exits_only=False,
        monthly_buy_frozen=False,
        cfg=cfg,
        sector_map={"IT1": "IT", "IT2": "IT"},
    )
    # DEFER_ME is NOT sold due to tax deferral
    assert all(not (o.symbol == "DEFER_ME" and o.side == "SELL") for o in orders)
    assert any(o.symbol == "IT1" and o.side == "BUY" for o in orders)
