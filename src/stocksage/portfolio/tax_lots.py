"""FIFO tax-lot ledger and Indian FY capital-gains computation (§4.2, §6.5)."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import date

from stocksage.config import CapitalGainsTaxConfig


@dataclass
class TaxLot:
    lot_id: str
    symbol: str
    buy_date: date
    qty: int
    buy_price: float
    buy_charges_deductible: float
    buy_stt: float
    remaining: int


@dataclass(frozen=True, slots=True)
class RealizedSale:
    lot_id: str
    symbol: str
    buy_date: date
    sell_date: date
    qty: int
    holding_days: int
    is_long_term: bool
    buy_value: float
    sell_value: float
    deductible_buy_charges: float
    deductible_sell_charges: float
    buy_stt: float
    sell_stt: float
    realized_gain: float
    fy: str


@dataclass(frozen=True, slots=True)
class FyTaxSummary:
    fy: str
    stcg_gross: float
    stcl_gross: float
    ltcg_gross: float
    ltcl_gross: float
    stcg_net_after_setoff: float
    ltcg_net_after_setoff: float
    ltcg_exemption_used: float
    taxable_stcg: float
    taxable_ltcg: float
    stcg_tax: float
    ltcg_tax: float
    cess: float
    total_tax: float
    stcl_carryforward_out: float
    ltcl_carryforward_out: float


def indian_fy_label(d: date) -> str:
    """Return Indian Financial Year string (e.g., ``2026-27`` for Apr 2026–Mar 2027)."""
    start_year = d.year if d.month >= 4 else d.year - 1
    end_yy = (start_year + 1) % 100
    return f"{start_year}-{end_yy:02d}"


class TaxLotLedger:
    """In-memory FIFO lot tracker supporting partial sells, cost allocation, and tax buckets."""

    def __init__(self, cg_cfg: CapitalGainsTaxConfig | None = None) -> None:
        self.cg_cfg = cg_cfg or CapitalGainsTaxConfig()
        self._lots: dict[str, deque[TaxLot]] = {}
        self._realized: list[RealizedSale] = []
        self._seq = 0

    def add_buy(
        self,
        *,
        symbol: str,
        buy_date: date,
        qty: int,
        price: float,
        deductible_charges: float = 0.0,
        stt: float = 0.0,
        lot_id: str | None = None,
    ) -> TaxLot:
        if qty <= 0 or price <= 0:
            raise ValueError(f"Invalid buy lot parameters: qty={qty}, price={price}")
        self._seq += 1
        lid = lot_id or f"{symbol}-{buy_date.isoformat()}-{self._seq}"
        lot = TaxLot(
            lot_id=lid,
            symbol=symbol,
            buy_date=buy_date,
            qty=qty,
            buy_price=price,
            buy_charges_deductible=deductible_charges,
            buy_stt=stt,
            remaining=qty,
        )
        self._lots.setdefault(symbol, deque()).append(lot)
        return lot

    def sell_fifo(
        self,
        *,
        symbol: str,
        sell_date: date,
        qty: int,
        price: float,
        deductible_charges: float = 0.0,
        stt: float = 0.0,
    ) -> list[RealizedSale]:
        if qty <= 0 or price <= 0:
            raise ValueError(f"Invalid sell parameters: qty={qty}, price={price}")
        queue = self._lots.get(symbol)
        available = sum(lot.remaining for lot in queue) if queue else 0
        if available < qty:
            raise ValueError(f"Insufficient {symbol} shares to sell {qty}; available={available}")

        sales: list[RealizedSale] = []
        remaining_to_sell = qty
        assert queue is not None

        while remaining_to_sell > 0:
            lot = queue[0]
            if sell_date < lot.buy_date:
                raise ValueError(f"Sell date {sell_date} precedes lot buy date {lot.buy_date}")
            take = min(remaining_to_sell, lot.remaining)
            buy_frac = take / lot.qty
            sell_frac = take / qty

            buy_val = take * lot.buy_price
            sell_val = take * price
            buy_chg = lot.buy_charges_deductible * buy_frac
            sell_chg = deductible_charges * sell_frac
            b_stt = lot.buy_stt * buy_frac
            s_stt = stt * sell_frac

            if self.cg_cfg.stt_deductible_in_cg:
                cost_basis = buy_val + buy_chg + b_stt
                net_proceeds = sell_val - sell_chg - s_stt
            else:
                cost_basis = buy_val + buy_chg
                net_proceeds = sell_val - sell_chg

            holding_days = (sell_date - lot.buy_date).days
            is_lt = holding_days > self.cg_cfg.ltcg_holding_days

            sale = RealizedSale(
                lot_id=lot.lot_id,
                symbol=symbol,
                buy_date=lot.buy_date,
                sell_date=sell_date,
                qty=take,
                holding_days=holding_days,
                is_long_term=is_lt,
                buy_value=buy_val,
                sell_value=sell_val,
                deductible_buy_charges=buy_chg,
                deductible_sell_charges=sell_chg,
                buy_stt=b_stt,
                sell_stt=s_stt,
                realized_gain=net_proceeds - cost_basis,
                fy=indian_fy_label(sell_date),
            )
            sales.append(sale)
            self._realized.append(sale)

            lot.remaining -= take
            remaining_to_sell -= take
            if lot.remaining == 0:
                queue.popleft()

        return sales

    def open_positions(self) -> dict[str, int]:
        return {
            sym: sum(lot.remaining for lot in lots)
            for sym, lots in self._lots.items()
            if any(lot.remaining > 0 for lot in lots)
        }

    def open_lots(self, symbol: str | None = None) -> list[TaxLot]:
        if symbol is not None:
            return [lot for lot in self._lots.get(symbol, ()) if lot.remaining > 0]
        return [lot for lots in self._lots.values() for lot in lots if lot.remaining > 0]

    def open_lots_by_symbol(self) -> dict[str, list[TaxLot]]:
        return {
            sym: [lot for lot in lots if lot.remaining > 0]
            for sym, lots in self._lots.items()
            if any(lot.remaining > 0 for lot in lots)
        }

    def apply_corporate_action(self, *, symbol: str, action_type: str, ratio: float) -> float:
        """Adjust open FIFO lot share counts & unit costs on SPLIT/BONUS ex-date.

        Returns integer fractional-share residual payout factor (always 0.0 for integer multipliers).
        """
        lots = self._lots.get(symbol)
        if not lots:
            return 0.0
        kind = action_type.upper()
        if kind == "SPLIT" and ratio > 0:
            mult = ratio
        elif kind == "BONUS" and ratio > 0:
            mult = 1.0 + ratio
        else:
            return 0.0

        for lot in lots:
            if lot.remaining <= 0:
                continue
            new_rem_exact = lot.remaining * mult
            new_rem = round(new_rem_exact)
            if new_rem > 0:
                lot.buy_price = lot.buy_price * lot.remaining / new_rem
                lot.qty = max(new_rem, round(lot.qty * mult))
                lot.remaining = new_rem
        return 0.0

    @property
    def realized_sales(self) -> list[RealizedSale]:
        return list(self._realized)


def compute_fy_capital_gains_tax(
    realized_sales: list[RealizedSale],
    *,
    fy: str,
    cfg: CapitalGainsTaxConfig,
    stcl_carryforward_in: float = 0.0,
    ltcl_carryforward_in: float = 0.0,
) -> FyTaxSummary:
    """Compute Indian FY capital-gains tax with within-year & cross-head loss set-off rules."""
    fy_sales = [s for s in realized_sales if s.fy == fy]

    stcg_gross = sum(s.realized_gain for s in fy_sales if not s.is_long_term and s.realized_gain > 0)
    stcl_gross = sum(-s.realized_gain for s in fy_sales if not s.is_long_term and s.realized_gain < 0)
    ltcg_gross = sum(s.realized_gain for s in fy_sales if s.is_long_term and s.realized_gain > 0)
    ltcl_gross = sum(-s.realized_gain for s in fy_sales if s.is_long_term and s.realized_gain < 0)

    net_st = stcg_gross - stcl_gross - stcl_carryforward_in
    net_lt = ltcg_gross - ltcl_gross - ltcl_carryforward_in

    # Short-term capital loss can offset both STCG and LTCG; LTCL offsets ONLY LTCG.
    if net_st < 0 and net_lt > 0:
        offset = min(-net_st, net_lt)
        net_st += offset
        net_lt -= offset

    stcg_net = max(0.0, net_st)
    ltcg_net = max(0.0, net_lt)
    stcl_cf_out = max(0.0, -net_st)
    ltcl_cf_out = max(0.0, -net_lt)

    exemption_used = min(ltcg_net, cfg.ltcg_annual_exemption_inr)
    taxable_stcg = stcg_net
    taxable_ltcg = max(0.0, ltcg_net - exemption_used)

    stcg_tax = taxable_stcg * cfg.stcg_rate
    ltcg_tax = taxable_ltcg * cfg.ltcg_rate
    cess = (stcg_tax + ltcg_tax) * cfg.cess_rate
    total_tax = stcg_tax + ltcg_tax + cess

    return FyTaxSummary(
        fy=fy,
        stcg_gross=stcg_gross,
        stcl_gross=stcl_gross,
        ltcg_gross=ltcg_gross,
        ltcl_gross=ltcl_gross,
        stcg_net_after_setoff=stcg_net,
        ltcg_net_after_setoff=ltcg_net,
        ltcg_exemption_used=exemption_used,
        taxable_stcg=taxable_stcg,
        taxable_ltcg=taxable_ltcg,
        stcg_tax=stcg_tax,
        ltcg_tax=ltcg_tax,
        cess=cess,
        total_tax=total_tax,
        stcl_carryforward_out=stcl_cf_out,
        ltcl_carryforward_out=ltcl_cf_out,
    )
