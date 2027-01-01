"""Golden tests for Indian delivery cost breakdown, fill circuit locks, and FIFO capital-gains tax."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from stocksage.config import load_config
from stocksage.execution import (
    BarSnapshot,
    OrderRequest,
    compute_trade_costs,
    execute_fill,
    impact_bps,
)
from stocksage.portfolio import TaxLotLedger, compute_fy_capital_gains_tax

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_golden_contract_note_buy_and_sell_breakdown() -> None:
    cfg = load_config(REPO_ROOT).costs

    # ₹1,00,000 zero-brokerage delivery BUY (from 1 Apr 2026: STT 0.1% on buy & sell)
    buy_costs = compute_trade_costs(side="BUY", notional=100_000.0, cfg=cfg, charge_dp=True)
    assert buy_costs.brokerage == 0.0
    assert buy_costs.stt == 100.0           # 0.1% of 1,00,000 = ₹100
    assert buy_costs.exchange_fee == 2.97   # 0.00297% of 1,00,000 = ₹2.97
    assert buy_costs.sebi_fee == 0.10       # ₹10 / 1 Cr * 1,00,000 = ₹0.10
    assert buy_costs.stamp_duty == 15.0     # 0.015% of 1,00,000 = ₹15
    assert buy_costs.gst == 0.55            # 18% of (2.97 + 0.10) = 0.5526 -> ₹0.55
    assert buy_costs.dp_charge == 0.0       # No DP on buy
    assert buy_costs.total_charges == 118.62
    assert buy_costs.deductible_charges == 18.62
    assert buy_costs.net_cash_impact == -100_118.62

    # ₹1,00,000 SELL: STT 0.1%, no stamp duty, DP charge ₹15.93 once per scrip per sell day
    sell_costs = compute_trade_costs(side="SELL", notional=100_000.0, cfg=cfg, charge_dp=True)
    assert sell_costs.stt == 100.0
    assert sell_costs.stamp_duty == 0.0
    assert sell_costs.dp_charge == 15.93
    assert sell_costs.total_charges == 119.55
    assert sell_costs.net_cash_impact == 99_880.45

    # Repeat fill of same scrip on same sell day does NOT double-charge DP
    sell_repeat = compute_trade_costs(side="SELL", notional=100_000.0, cfg=cfg, charge_dp=False)
    assert sell_repeat.dp_charge == 0.0
    assert sell_repeat.total_charges == 103.62


def test_fill_model_respects_circuit_locks_limits_and_impact_cap() -> None:
    cfg = load_config(REPO_ROOT).costs

    # Impact cap at 150 bps for very large orders relative to liquidity
    assert impact_bps(100_000.0, 50_000_000.0, cfg.impact) == pytest.approx(10.0 + 100.0 * (0.002**0.5))
    assert impact_bps(10_000_000.0, 2_000_000.0, cfg.impact) == 150.0

    # Upper-circuit locked open blocks BUY -> NO_FILL
    uc_bar = BarSnapshot(open=120.0, high=120.0, low=120.0, close=120.0, prev_close=100.0)
    buy_uc = execute_fill(
        order=OrderRequest(symbol="MIDCAP", side="BUY", qty=100, limit_price=125.0),
        next_bar=uc_bar,
        median_value_60d=50_000_000.0,
        costs_cfg=cfg,
    )
    assert buy_uc.status == "NO_FILL"
    assert buy_uc.reason == "UPPER_CIRCUIT_LOCKED"

    # Lower-circuit locked open defers SELL -> DEFER
    lc_bar = BarSnapshot(open=80.0, high=80.0, low=80.0, close=80.0, prev_close=100.0)
    sell_lc = execute_fill(
        order=OrderRequest(symbol="MIDCAP", side="SELL", qty=100, limit_price=75.0),
        next_bar=lc_bar,
        median_value_60d=50_000_000.0,
        costs_cfg=cfg,
    )
    assert sell_lc.status == "DEFER"
    assert sell_lc.reason == "LOWER_CIRCUIT_LOCKED"

    # Normal open fills at open * (1 + bps/10000)
    normal_bar = BarSnapshot(open=1000.0, high=1020.0, low=995.0, close=1010.0, prev_close=998.0)
    fill = execute_fill(
        order=OrderRequest(symbol="TCS", side="BUY", qty=100, limit_price=1005.0),
        next_bar=normal_bar,
        median_value_60d=100_000_000.0,
        costs_cfg=cfg,
    )
    assert fill.status == "FILLED"
    assert fill.fill_price is not None and fill.fill_price > 1000.0
    assert fill.costs is not None


def test_golden_fifo_lots_and_indian_fy_tax_setoff_rules() -> None:
    cg_cfg = load_config(REPO_ROOT).tax.capital_gains
    ledger = TaxLotLedger(cg_cfg)

    # Lot 1 (Long-term gain > 365 days): Buy 100 @ 1000 on 2025-05-01 -> Sell 100 @ 3500 on 2026-06-01
    # Gain = 250,000 - deductible(100 buy + 100 sell) = 249,800 (STT excluded per Sec 48)
    ledger.add_buy(symbol="WIN", buy_date=date(2025, 5, 1), qty=100, price=1000.0, deductible_charges=100.0, stt=100.0)
    ledger.sell_fifo(symbol="WIN", sell_date=date(2026, 6, 1), qty=100, price=3500.0, deductible_charges=100.0, stt=350.0)

    # Lot 2 (Short-term loss <= 365 days): Buy 100 @ 1000 on 2026-04-15 -> Sell 100 @ 700 on 2026-08-01
    # Loss = 70,000 - 100,000 = -30,000 (clean 0 deductible charges to keep arithmetic exact)
    ledger.add_buy(symbol="LOS", buy_date=date(2026, 4, 15), qty=100, price=1000.0)
    ledger.sell_fifo(symbol="LOS", sell_date=date(2026, 8, 1), qty=100, price=700.0)

    summary = compute_fy_capital_gains_tax(ledger.realized_sales, fy="2026-27", cfg=cg_cfg)
    # Net STCL = 30,000 offsets LTCG 249,800 -> net LTCG = 219,800
    assert summary.ltcg_gross == pytest.approx(249_800.0)
    assert summary.stcl_gross == pytest.approx(30_000.0)
    assert summary.ltcg_net_after_setoff == pytest.approx(219_800.0)
    assert summary.ltcg_exemption_used == pytest.approx(125_000.0)
    assert summary.taxable_ltcg == pytest.approx(94_800.0)
    expected_ltcg_tax = 94_800.0 * 0.125
    expected_cess = expected_ltcg_tax * 0.04
    assert summary.ltcg_tax == pytest.approx(expected_ltcg_tax)
    assert summary.cess == pytest.approx(expected_cess)
    assert summary.total_tax == pytest.approx(expected_ltcg_tax + expected_cess)

    # Now test asymmetry: LTCL CANNOT offset STCG
    ledger2 = TaxLotLedger(cg_cfg)
    ledger2.add_buy(symbol="LT_LOSE", buy_date=date(2025, 1, 10), qty=10, price=1000.0)
    ledger2.sell_fifo(symbol="LT_LOSE", sell_date=date(2026, 5, 10), qty=10, price=500.0)  # -5000 LTCL
    ledger2.add_buy(symbol="ST_WIN", buy_date=date(2026, 5, 1), qty=10, price=1000.0)
    ledger2.sell_fifo(symbol="ST_WIN", sell_date=date(2026, 7, 1), qty=10, price=2000.0)  # +10000 STCG

    asym = compute_fy_capital_gains_tax(ledger2.realized_sales, fy="2026-27", cfg=cg_cfg)
    assert asym.taxable_stcg == pytest.approx(10_000.0)
    assert asym.ltcl_carryforward_out == pytest.approx(5_000.0)
    assert asym.total_tax == pytest.approx(10_000.0 * 0.20 * 1.04)
