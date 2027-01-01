"""Shared fill simulator called identically by backtest and paper trading (§6.4)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from stocksage.config import CostsConfig
from stocksage.execution.costs import CostBreakdown, compute_trade_costs
from stocksage.execution.impact import impact_bps

FillStatus = Literal["FILLED", "NO_FILL", "DEFER"]


@dataclass(frozen=True, slots=True)
class OrderRequest:
    symbol: str
    side: Literal["BUY", "SELL"]
    qty: int
    order_type: Literal["limit_at_open", "market_at_open"] = "limit_at_open"
    limit_price: float | None = None


@dataclass(frozen=True, slots=True)
class BarSnapshot:
    open: float
    high: float
    low: float
    close: float
    prev_close: float | None = None
    is_upper_locked: bool | None = None
    is_lower_locked: bool | None = None


@dataclass(frozen=True, slots=True)
class FillResult:
    symbol: str
    side: Literal["BUY", "SELL"]
    status: FillStatus
    qty: int
    fill_price: float | None
    slippage_bps: float
    costs: CostBreakdown | None
    reason: str


def is_upper_locked(bar: BarSnapshot) -> bool:
    """Detect an upper-circuit-locked open session."""
    if bar.is_upper_locked is not None:
        return bar.is_upper_locked
    if bar.open == bar.high == bar.low == bar.close and bar.prev_close and bar.prev_close > 0:
        return (bar.close / bar.prev_close - 1.0) >= 0.015
    return False


def is_lower_locked(bar: BarSnapshot) -> bool:
    """Detect a lower-circuit-locked session blocking delivery exits."""
    if bar.is_lower_locked is not None:
        return bar.is_lower_locked
    if bar.open == bar.high == bar.low == bar.close and bar.prev_close and bar.prev_close > 0:
        return (bar.close / bar.prev_close - 1.0) <= -0.015
    return False


def execute_fill(
    *,
    order: OrderRequest,
    next_bar: BarSnapshot,
    median_value_60d: float,
    costs_cfg: CostsConfig,
    charge_dp: bool = True,
) -> FillResult:
    """Simulate next-open fill with circuit lock guards, optional limit price, and market impact."""
    if order.qty <= 0:
        raise ValueError(f"Order qty must be positive, got {order.qty}")
    if next_bar.open <= 0:
        raise ValueError(f"next_bar.open must be positive, got {next_bar.open}")

    if order.side == "BUY" and is_upper_locked(next_bar):
        return FillResult(
            symbol=order.symbol,
            side="BUY",
            status="NO_FILL",
            qty=0,
            fill_price=None,
            slippage_bps=0.0,
            costs=None,
            reason="UPPER_CIRCUIT_LOCKED",
        )

    if order.side == "SELL" and is_lower_locked(next_bar):
        return FillResult(
            symbol=order.symbol,
            side="SELL",
            status="DEFER",
            qty=0,
            fill_price=None,
            slippage_bps=0.0,
            costs=None,
            reason="LOWER_CIRCUIT_LOCKED",
        )

    if order.order_type == "limit_at_open" and order.limit_price is not None:
        if order.side == "BUY" and next_bar.open > order.limit_price:
            return FillResult(
                symbol=order.symbol,
                side="BUY",
                status="NO_FILL",
                qty=0,
                fill_price=None,
                slippage_bps=0.0,
                costs=None,
                reason="LIMIT_BREACH_ABOVE",
            )
        if order.side == "SELL" and next_bar.open < order.limit_price:
            return FillResult(
                symbol=order.symbol,
                side="SELL",
                status="DEFER",
                qty=0,
                fill_price=None,
                slippage_bps=0.0,
                costs=None,
                reason="LIMIT_BREACH_BELOW",
            )

    est_value = next_bar.open * order.qty
    bps = impact_bps(est_value, median_value_60d, costs_cfg.impact)
    sign = 1.0 if order.side == "BUY" else -1.0
    fill_px = next_bar.open * (1.0 + sign * bps / 10_000.0)
    notional = fill_px * order.qty
    costs = compute_trade_costs(
        side=order.side,
        notional=notional,
        cfg=costs_cfg,
        charge_dp=charge_dp,
    )
    return FillResult(
        symbol=order.symbol,
        side=order.side,
        status="FILLED",
        qty=order.qty,
        fill_price=fill_px,
        slippage_bps=bps,
        costs=costs,
        reason="FILLED_AT_OPEN",
    )
