"""Square-root market impact model shared across backtest and paper trading (§6.4–6.5)."""

from __future__ import annotations

import math

from stocksage.config import ImpactConfig


def impact_bps(
    order_value: float,
    median_value_60d: float,
    cfg: ImpactConfig | None = None,
) -> float:
    """Compute one-way execution slippage in basis points.

    Formula (§6.4): ``min(cap_bps, base_bps + coeff_bps * sqrt(order_value / median_value_60d))``.
    """
    params = cfg or ImpactConfig()
    if order_value < 0:
        raise ValueError(f"order_value must be non-negative, got {order_value}")
    if median_value_60d <= 0:
        raise ValueError(f"median_value_60d must be positive, got {median_value_60d}")
    if order_value == 0:
        return 0.0
    raw_bps = params.base_bps + params.coeff_bps * math.sqrt(order_value / median_value_60d)
    return min(params.cap_bps, raw_bps)
