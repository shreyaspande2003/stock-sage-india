"""Outbound-only Telegram summary and alert dispatcher (§5.3, §6.6)."""

from __future__ import annotations

import os
from datetime import date

import httpx

from stocksage.portfolio.construct import PlannedOrder
from stocksage.quality.checks import QualityReport
from stocksage.signals.regime import RegimeSnapshot


def format_daily_telegram_summary(
    *,
    trade_date: date,
    nav: float,
    drawdown_pct: float,
    effective_exposure: float,
    quality: QualityReport,
    regime: RegimeSnapshot,
    orders: tuple[PlannedOrder, ...],
    prior_exposure: float | None = None,
    kill_switch_active: bool = False,
) -> str:
    """Format concise EOD summary + high-signal state transitions (no intraday price alerts)."""
    data_line = "GREEN" if quality.passed else "FAIL -> NO TRADE (EXITS ONLY)"
    lines = [
        f"StockSage 2 | {trade_date.isoformat()}",
        f"Data: {data_line}",
        f"Trend: {regime.trend_state} | Breadth: {regime.breadth:.1f}% | E: {effective_exposure * 100:.0f}%",
        f"NAV: INR {nav:,.0f} | DD: {drawdown_pct:.1f}%",
    ]
    if prior_exposure is not None and abs(effective_exposure - prior_exposure) > 1e-6:
        lines.append(f"ALERT: Exposure E changed {prior_exposure * 100:.0f}% -> {effective_exposure * 100:.0f}%")
    if kill_switch_active:
        lines.append("ALERT: Kill switch active (-15% drawdown rung hit) — new buys halted")

    sells = [o for o in orders if o.side == "SELL"]
    buys = [o for o in orders if o.side == "BUY"]
    if sells:
        sell_txt = ", ".join(f"{o.symbol} x{o.qty} ({o.reason})" for o in sells)
        lines.append(f"Exits due next open: {sell_txt}")
    if buys:
        buy_txt = ", ".join(f"{o.symbol} x{o.qty}" for o in buys)
        lines.append(f"Rebalance buys due: {buy_txt}")
    if not sells and not buys:
        lines.append("Orders: NO ACTION")

    return "\n".join(lines)


def send_telegram_alert(
    text: str,
    *,
    bot_token: str | None = None,
    chat_id: str | None = None,
    timeout_seconds: float = 10.0,
) -> bool:
    """Send outbound Telegram message when credentials exist; returns False silently if unconfigured."""
    token = bot_token or os.environ.get("TELEGRAM_BOT_TOKEN")
    target = chat_id or os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not target:
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    resp = httpx.post(url, json={"chat_id": target, "text": text}, timeout=timeout_seconds)
    resp.raise_for_status()
    return True
