"""Shared execution primitives: market impact, statutory/broker cost model, and fill simulator."""

from stocksage.execution.costs import CostBreakdown, compute_trade_costs
from stocksage.execution.fills import (
    BarSnapshot,
    FillResult,
    FillStatus,
    OrderRequest,
    execute_fill,
    is_lower_locked,
    is_upper_locked,
)
from stocksage.execution.impact import impact_bps

__all__ = [
    "BarSnapshot",
    "CostBreakdown",
    "FillResult",
    "FillStatus",
    "OrderRequest",
    "compute_trade_costs",
    "execute_fill",
    "impact_bps",
    "is_lower_locked",
    "is_upper_locked",
]
