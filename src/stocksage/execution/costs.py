"""Indian NSE cash delivery transaction cost breakdown (§6.5)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from stocksage.config import CostsConfig

_PAISE = Decimal("0.01")
_RUPEE = Decimal(1)


def _round_paise(amount: float) -> float:
    return float(Decimal(str(amount)).quantize(_PAISE, rounding=ROUND_HALF_UP))


def _round_rupee(amount: float) -> float:
    return float(Decimal(str(amount)).quantize(_RUPEE, rounding=ROUND_HALF_UP))


@dataclass(frozen=True, slots=True)
class CostBreakdown:
    """Exact rupee breakdown matching an Indian equity delivery contract note."""

    side: Literal["BUY", "SELL"]
    notional: float
    brokerage: float
    stt: float
    exchange_fee: float
    sebi_fee: float
    stamp_duty: float
    gst: float
    dp_charge: float

    @property
    def total_charges(self) -> float:
        return _round_paise(
            self.brokerage
            + self.stt
            + self.exchange_fee
            + self.sebi_fee
            + self.stamp_duty
            + self.gst
            + self.dp_charge
        )

    @property
    def deductible_charges(self) -> float:
        """All charges except STT (which is non-deductible under Income Tax Act Sec 48)."""
        return _round_paise(self.total_charges - self.stt)

    @property
    def net_cash_impact(self) -> float:
        """Signed portfolio cash flow: negative for BUY outflow, positive for SELL inflow."""
        if self.side == "BUY":
            return _round_paise(-(self.notional + self.total_charges))
        return _round_paise(self.notional - self.total_charges)


def compute_trade_costs(
    *,
    side: Literal["BUY", "SELL"],
    notional: float,
    cfg: CostsConfig,
    charge_dp: bool = True,
) -> CostBreakdown:
    """Compute statutory and broker delivery charges for a BUY or SELL fill."""
    if notional <= 0:
        raise ValueError(f"notional must be positive, got {notional}")

    # Brokerage: percentage capped at cap_per_order (when pct > 0) plus optional flat fee.
    pct_brok = notional * (cfg.brokerage.pct / 100.0)
    if cfg.brokerage.pct > 0 and cfg.brokerage.cap_per_order is not None:
        pct_brok = min(pct_brok, cfg.brokerage.cap_per_order)
    brokerage = _round_paise(pct_brok + cfg.brokerage.flat_per_order)

    # STT on delivery value (0.1% buy and sell from 1 Apr 2026).
    stt_pct = cfg.stt.buy_pct if side == "BUY" else cfg.stt.sell_pct
    stt_raw = notional * (stt_pct / 100.0)
    stt = _round_rupee(stt_raw) if cfg.stt.round_to_rupee else _round_paise(stt_raw)

    # Exchange transaction charge & SEBI turnover fee (₹10 / ₹1 Cr = 1e-6).
    exchange_fee = _round_paise(notional * (cfg.exchange.txn_pct / 100.0))
    sebi_fee = _round_paise(notional * (cfg.sebi.turnover_per_cr / 10_000_000.0))

    # Stamp duty applies to buy side only.
    if side == "BUY":
        stamp_raw = notional * (cfg.stamp_duty.buy_pct / 100.0)
        stamp_duty = _round_rupee(stamp_raw) if cfg.stamp_duty.round_to_rupee else _round_paise(stamp_raw)
    else:
        stamp_duty = 0.0

    # GST applies at 18% on brokerage + exchange txn + SEBI turnover fee.
    gst = _round_paise((brokerage + exchange_fee + sebi_fee) * (cfg.gst.pct / 100.0))

    # DP charge applies once per scrip per sell day; zero on BUY or repeat same-day SELL fills.
    dp_charge = 0.0
    if side == "SELL" and charge_dp and cfg.dp_charge.per_sell_scrip_day > 0:
        if cfg.dp_charge.includes_gst:
            dp_charge = _round_paise(cfg.dp_charge.per_sell_scrip_day)
        else:
            dp_charge = _round_paise(cfg.dp_charge.per_sell_scrip_day * (1.0 + cfg.gst.pct / 100.0))

    return CostBreakdown(
        side=side,
        notional=_round_paise(notional),
        brokerage=brokerage,
        stt=stt,
        exchange_fee=exchange_fee,
        sebi_fee=sebi_fee,
        stamp_duty=stamp_duty,
        gst=gst,
        dp_charge=dp_charge,
    )
