"""Self-contained local static HTML nightly/weekly report covering all 6 Spec §6.6 screens."""

from __future__ import annotations

import html
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from stocksage.ledger.chain import ChainVerificationResult
from stocksage.portfolio.construct import PlannedOrder
from stocksage.portfolio.tax_lots import TaxLot
from stocksage.quality.checks import QualityReport
from stocksage.signals.regime import RegimeSnapshot


@dataclass(frozen=True, slots=True)
class ReportContext:
    trade_date: date
    run_id: str
    git_commit: str
    config_hash: str
    data_hash: str
    nav: float
    cash: float
    drawdown_pct: float
    effective_exposure: float
    kill_switch_active: bool
    monthly_buy_frozen: bool
    quality: QualityReport
    regime: RegimeSnapshot
    orders: tuple[PlannedOrder, ...]
    open_lots: tuple[TaxLot, ...]
    close_map: dict[str, float]
    chain_status: ChainVerificationResult
    trial_count: int
    preview_orders: tuple[PlannedOrder, ...] = ()
    reconcile_summary: str = "No recent fills to reconcile"
    drift_summary: str = "Paper / shadow drift tracking nominal"
    recent_runs: tuple[dict[str, str], ...] = ()
    gate_summary: str = "Pending full historical G1 validation"
    ltcg_holding_days: int = 365


def _esc(val: object) -> str:
    return html.escape(str(val), quote=True)


def _badge(ok: bool, yes_label: str, no_label: str) -> str:
    cls = "badge-ok" if ok else "badge-warn"
    return f'<span class="badge {cls}">{_esc(yes_label if ok else no_label)}</span>'


def _render_orders_table(orders: tuple[PlannedOrder, ...], empty_msg: str) -> str:
    if not orders:
        return f'<div class="empty-banner">{_esc(empty_msg)}</div>'
    rows = []
    for o in orders:
        lim = f"₹{o.limit_price:,.2f}" if o.limit_price is not None else "MKT"
        side_cls = "side-buy" if o.side == "BUY" else "side-sell"
        rows.append(
            f"<tr><td>{_esc(o.symbol)}</td>"
            f'<td class="{side_cls}">{_esc(o.side)}</td>'
            f"<td>{o.qty}</td>"
            f"<td>{_esc(o.order_type)}</td>"
            f"<td>{lim}</td>"
            f"<td>{_esc(o.reason)}</td></tr>"
        )
    return (
        "<table><thead><tr><th>Symbol</th><th>Side</th><th>Qty</th><th>Type</th><th>Limit</th><th>Reason</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def _render_portfolio_table(
    open_lots: tuple[TaxLot, ...],
    close_map: dict[str, float],
    nav: float,
    trade_date: date,
    ltcg_holding_days: int,
) -> str:
    if not open_lots:
        return '<div class="empty-banner">100% Cash / Liquid Sleeve C (no open equity positions).</div>'
    rows = []
    for lot in sorted(open_lots, key=lambda x: (x.symbol, x.buy_date)):
        if lot.remaining <= 0:
            continue
        cur_px = close_map.get(lot.symbol, lot.buy_price)
        val = lot.remaining * cur_px
        cost = lot.remaining * lot.buy_price
        pnl = val - cost
        pnl_pct = (cur_px / lot.buy_price - 1.0) * 100.0 if lot.buy_price > 0 else 0.0
        wt = (val / nav * 100.0) if nav > 0 else 0.0
        held_days = (trade_date - lot.buy_date).days
        is_lt = held_days > ltcg_holding_days
        days_left = max(0, (ltcg_holding_days + 1) - held_days)
        bucket = "LTCG (12.5%)" if is_lt else f"STCG (20%, {days_left}d to LT)"
        rows.append(
            f"<tr><td>{_esc(lot.symbol)}</td>"
            f"<td>{_esc(lot.buy_date.isoformat())}</td>"
            f"<td>{lot.remaining}</td>"
            f"<td>₹{lot.buy_price:,.2f}</td>"
            f"<td>₹{cur_px:,.2f}</td>"
            f"<td>{wt:.2f}%</td>"
            f'<td class="{"side-buy" if pnl >= 0 else "side-sell"}">₹{pnl:+,.0f} ({pnl_pct:+.1f}%)</td>'
            f"<td>{_esc(bucket)}</td></tr>"
        )
    return (
        "<table><thead><tr><th>Symbol</th><th>Buy Date</th><th>Qty</th><th>Avg Cost</th>"
        "<th>Last Close</th><th>Weight</th><th>Unrealised P&amp;L</th><th>Tax Bucket</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def render_html_report(ctx: ReportContext) -> str:
    """Render all 6 StockSage 2 monitoring screens into one self-contained local HTML page."""
    action_empty = (
        "NO TRADE — Quality gate failed (exits only mode active)"
        if ctx.quality.exits_only
        else "NO ACTION — No exits or rebalance trades due today"
    )
    quality_rows = "".join(
        f"<tr><td>{_esc(c.name)}</td><td>{_badge(c.passed, 'PASS', 'FAIL')}</td><td>{_esc(c.message)}</td></tr>"
        for c in ctx.quality.checks
    )
    runs_rows = "".join(
        f"<tr><td>{_esc(r.get('run_id', ''))}</td><td>{_esc(r.get('status', ''))}</td>"
        f"<td><code>{_esc(r.get('config_hash', '')[:12])}</code></td>"
        f"<td><code>{_esc(r.get('data_hash', '')[:12])}</code></td>"
        f"<td>{_esc(r.get('finished', ''))}</td></tr>"
        for r in ctx.recent_runs
    ) or '<tr><td colspan="5">Current session run only</td></tr>'

    cash_pct = (ctx.cash / ctx.nav * 100.0) if ctx.nav > 0 else 100.0

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>StockSage 2 — {_esc(ctx.trade_date.isoformat())}</title>
<style>
  :root {{
    --bg: #0b0e14; --card: #131822; --border: #232a38; --text: #e6edf3;
    --muted: #8b949e; --accent: #58a6ff; --ok: #2ea043; --warn: #f85149; --amber: #d29922;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 24px; background: var(--bg); color: var(--text); font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; line-height: 1.5; }}
  .container {{ max-width: 1180px; margin: 0 auto; }}
  header {{ display: flex; justify-content: space-between; align-items: baseline; border-bottom: 1px solid var(--border); padding-bottom: 12px; margin-bottom: 20px; }}
  h1 {{ margin: 0; font-size: 1.35rem; }}
  h2 {{ margin: 0 0 12px 0; font-size: 1.05rem; color: var(--accent); }}
  .meta {{ font-size: 0.85rem; color: var(--muted); }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 12px; margin-bottom: 20px; }}
  .kpi {{ background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 12px 14px; }}
  .kpi-label {{ font-size: 0.78rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }}
  .kpi-val {{ font-size: 1.15rem; font-weight: 600; margin-top: 4px; }}
  .section {{ background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 16px; margin-bottom: 16px; }}
  .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.75rem; font-weight: 600; }}
  .badge-ok {{ background: rgba(46, 160, 67, 0.2); color: #3fb950; border: 1px solid rgba(46, 160, 67, 0.4); }}
  .badge-warn {{ background: rgba(248, 81, 73, 0.2); color: #ff7b72; border: 1px solid rgba(248, 81, 73, 0.4); }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.9rem; }}
  th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }}
  th {{ color: var(--muted); font-weight: 600; font-size: 0.8rem; text-transform: uppercase; }}
  .side-buy {{ color: #3fb950; font-weight: 600; }}
  .side-sell {{ color: #ff7b72; font-weight: 600; }}
  .empty-banner {{ padding: 12px; border-radius: 6px; background: rgba(88, 166, 255, 0.08); border: 1px dashed var(--border); color: var(--muted); }}
  code {{ font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 0.85em; }}
</style>
</head>
<body>
<div class="container">
  <header>
    <div>
      <h1>StockSage 2 — End-of-Day Portfolio Report</h1>
      <div class="meta">Trade Date: <strong>{_esc(ctx.trade_date.isoformat())}</strong> · Run: <code>{_esc(ctx.run_id)}</code></div>
    </div>
    <div class="meta">Commit: <code>{_esc(ctx.git_commit[:10])}</code> · Config: <code>{_esc(ctx.config_hash[:12])}</code></div>
  </header>

  <div class="grid">
    <div class="kpi"><div class="kpi-label">Data Gate</div><div class="kpi-val">{_badge(ctx.quality.passed, 'GREEN (OK)', 'NO TRADE (EXITS ONLY)')}</div></div>
    <div class="kpi"><div class="kpi-label">Nifty 500 Trend</div><div class="kpi-val">{_badge(ctx.regime.trend_state == 'ON', 'ON', 'OFF')}</div></div>
    <div class="kpi"><div class="kpi-label">Pool Breadth</div><div class="kpi-val">{ctx.regime.breadth:.1f}%</div></div>
    <div class="kpi"><div class="kpi-label">Exposure Budget E</div><div class="kpi-val">{ctx.effective_exposure * 100:.0f}% (cash {cash_pct:.1f}%)</div></div>
    <div class="kpi"><div class="kpi-label">NAV / Drawdown</div><div class="kpi-val">₹{ctx.nav:,.0f} ({ctx.drawdown_pct:.1f}% DD)</div></div>
    <div class="kpi"><div class="kpi-label">Safety Guards</div><div class="kpi-val">{_badge(not ctx.kill_switch_active and not ctx.monthly_buy_frozen, 'NORMAL', 'HALT / FREEZE')}</div></div>
  </div>

  <div class="section">
    <h2>1. Today — Action Order Sheet (Next Open)</h2>
    {_render_orders_table(ctx.orders, action_empty)}
  </div>

  <div class="section">
    <h2>2. Portfolio — Tax Lots &amp; 12-Month Countdown</h2>
    {_render_portfolio_table(ctx.open_lots, ctx.close_map, ctx.nav, ctx.trade_date, ctx.ltcg_holding_days)}
  </div>

  <div class="section">
    <h2>3. Rebalance Preview — What Would Change If Rebalanced Today</h2>
    {_render_orders_table(ctx.preview_orders, 'No simulated rebalance preview orders attached for this run.')}
  </div>

  <div class="section">
    <h2>4. Research &amp; Promotion Gates</h2>
    <p>Pre-registered trials logged: <strong>{ctx.trial_count}</strong> · Latest gate summary: {_esc(ctx.gate_summary)}</p>
  </div>

  <div class="section">
    <h2>5. Ledger Integrity, Reconciliation &amp; Drift Monitor</h2>
    <p>Hash chain: {_badge(ctx.chain_status.valid, f'VERIFIED ({ctx.chain_status.length} links)', 'BROKEN')} · Latest hash: <code>{_esc(ctx.chain_status.latest_chain_hash[:16])}</code></p>
    <p>Reconciliation: {_esc(ctx.reconcile_summary)}</p>
    <p>Drift monitor: {_esc(ctx.drift_summary)}</p>
  </div>

  <div class="section">
    <h2>6. System Health &amp; Data Quality Checks</h2>
    <table><thead><tr><th>Check</th><th>Status</th><th>Detail</th></tr></thead><tbody>{quality_rows}</tbody></table>
    <h3 style="margin-top:16px;font-size:0.95rem;">Recent Jobs</h3>
    <table><thead><tr><th>Run ID</th><th>Status</th><th>Config Hash</th><th>Data Hash</th><th>Finished</th></tr></thead><tbody>{runs_rows}</tbody></table>
  </div>
</div>
</body>
</html>
"""


def write_html_report(ctx: ReportContext, output_path: str | Path) -> Path:
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".html.tmp")
    tmp.write_text(render_html_report(ctx), encoding="utf-8")
    tmp.replace(target)
    return target
