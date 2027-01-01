import React from 'react';
import { CriticalGateBanner, DataStatusPill, EvidenceCard, KpiTile, RunProvenanceBar } from './Primitives.jsx';

export default function CommandCentre({ envelope, loading, onRefresh, navigate, onInspectStock, onInspectEvent }) {
  const payload = envelope?.payload || {};
  const pulse = payload.market_pulse || {};
  const regime = pulse.regime || {};
  const port = payload.portfolio_watch || {};
  const shortlist = payload.shortlist || [];
  const changes = payload.what_changed || [];
  const actions = payload.action_centre || [];
  const ops = payload.operations || {};

  return (
    <div>
      <div className="v3-card-head">
        <div>
          <h1 style={{ margin: 0, fontSize: '1.25rem' }}>Command Centre</h1>
          <div className="v3-muted">End-of-day market regime, exceptions, factor candidates, and human-approved order sheet.</div>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" className="v3-btn" onClick={onRefresh} disabled={loading}>
            {loading ? 'Refreshing...' : 'Refresh EOD'}
          </button>
          <button type="button" className="v3-btn primary" onClick={() => navigate('/discover')}>
            Open Screener →
          </button>
        </div>
      </div>

      {/* §5.2 Critical UX rule: NO TRADE / EXITS ONLY sits ABOVE candidates whenever critical data fails */}
      <CriticalGateBanner dataQuality={envelope?.data_quality} status={envelope?.status} asOf={envelope?.as_of} />

      {/* Row 1: Market Pulse + Portfolio Watch */}
      <div className="v3-grid-4">
        <KpiTile
          label="Market Regime"
          value={regime.trend_state || 'UNKNOWN'}
          sub={regime.exposure_E !== undefined ? `Exposure Budget E: ${(regime.exposure_E * 100).toFixed(0)}%` : 'Fail-closed'}
          status={regime.trend_state}
          onClick={() => navigate('/strategies')}
        />
        <KpiTile
          label="Nifty 500 & Breadth"
          value={pulse.nifty500 ? `₹${Number(pulse.nifty500).toLocaleString('en-IN')}` : 'UNAVAILABLE'}
          sub={`Pool Breadth: ${pulse.breadth_pct != null ? `${pulse.breadth_pct}%` : 'UNAVAILABLE'}`}
          status={pulse.nifty500 ? 'EOD' : 'UNAVAILABLE'}
        />
        <KpiTile
          label="India VIX & Nifty 50"
          value={pulse.india_vix != null ? Number(pulse.india_vix).toFixed(2) : 'UNAVAILABLE'}
          sub={`Nifty 50: ${pulse.nifty50 ? Number(pulse.nifty50).toLocaleString('en-IN') : 'UNAVAILABLE'}`}
          status={pulse.india_vix_status || 'UNAVAILABLE'}
        />
        <KpiTile
          label="Portfolio NAV & DD"
          value={port.nav ? `₹${Number(port.nav).toLocaleString('en-IN')}` : '₹0 (No Fills)'}
          sub={`Invested: ${port.invested_pct ?? 0}% · DD: ${port.drawdown_pct ?? 0}%`}
          status={(port.drawdown_pct || 0) >= 15 ? 'FAILED' : 'EOD'}
          onClick={() => navigate('/portfolio')}
        />
      </div>

      {/* Explicit Regime Rules Box */}
      <div className="v3-card">
        <div className="v3-card-head">
          <h2 className="v3-card-title">Regime Rule Provenance &amp; Candidate Pool Funnel</h2>
          <span className="v3-muted">
            Eligible Pool: <strong className="num">{payload.excluded_summary?.eligible ?? 0}</strong> /{' '}
            <span className="num">{payload.excluded_summary?.total ?? 0}</span> NSE EQ symbols
          </span>
        </div>
        <p style={{ margin: 0, fontSize: '0.86rem', color: 'var(--text-secondary)' }}>
          {regime.rule_explanation || 'Regime threshold calculation unavailable.'}
        </p>
      </div>

      {/* Row 2: What Changed + Action Centre */}
      <div className="v3-grid-2">
        <div className="v3-card">
          <div className="v3-card-head">
            <h2 className="v3-card-title">What Changed (Recent Corporate &amp; Market Events)</h2>
            <button type="button" className="v3-btn" onClick={() => navigate('/intelligence')}>Feed →</button>
          </div>
          {changes.length === 0 ? (
            <div className="v3-muted">No corporate action or regulatory events recorded in lake yet.</div>
          ) : (
            changes.slice(0, 5).map((ev) => (
              <EvidenceCard
                key={ev.event_id}
                title={ev.title}
                why={ev.in_portfolio ? 'Affects open portfolio holding' : 'Observed in exchange corporate actions'}
                source={ev.source}
                timestamp={ev.date}
                tags={[ev.type, ...(ev.in_portfolio ? ['HELD'] : [])]}
                onOpen={() => (onInspectEvent ? onInspectEvent(ev.event_id) : navigate(`/events/${ev.event_id}`))}
              />
            ))
          )}
        </div>

        <div className="v3-card">
          <div className="v3-card-head">
            <h2 className="v3-card-title">Action Centre (Human Approval Required)</h2>
            <DataStatusPill state={actions.length ? 'EXITS_ONLY' : 'PASS'} label={`${actions.length} Proposed`} />
          </div>
          <p className="v3-muted" style={{ marginTop: 0 }}>
            Proposed actions are order-sheet candidates, never auto-submitted orders.
          </p>
          {actions.length === 0 ? (
            <div className="v3-banner warn" style={{ marginBottom: 0 }}>
              <strong>NO ACTION / NO NEW ORDERS DUE</strong> — Follow pre-committed runbook rules.
            </div>
          ) : (
            <div className="v3-table-wrap">
              <table className="v3-table">
                <thead>
                  <tr><th>Symbol</th><th>Side</th><th>Qty</th><th>Limit</th><th>Reason</th></tr>
                </thead>
                <tbody>
                  {actions.map((o) => (
                    <tr key={`${o.symbol}-${o.side}`}>
                      <td><button type="button" className="v3-btn" onClick={() => navigate(`/stocks/${o.symbol}`)}>{o.symbol}</button></td>
                      <td><DataStatusPill state={o.side === 'BUY' ? 'PASS' : 'FAILED'} label={o.side} /></td>
                      <td className="num">{o.qty}</td>
                      <td className="num">{o.limit_price ? `₹${o.limit_price}` : 'MKT'}</td>
                      <td><code>{o.reason}</code></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      {/* Row 3: Opportunity Shortlist */}
      <div className="v3-card">
        <div className="v3-card-head">
          <h2 className="v3-card-title">Opportunity Shortlist (Risk-Adjusted 6m+12m Momentum)</h2>
          <button type="button" className="v3-btn" onClick={() => navigate('/discover')}>Full Screener →</button>
        </div>
        {shortlist.length === 0 ? (
          <div className="v3-muted">No ranked candidates available until historical EOD bars reach ≥ 252 trading sessions.</div>
        ) : (
          <div className="v3-table-wrap">
            <table className="v3-table">
              <thead>
                <tr>
                  <th>Rank</th><th>Symbol</th><th>Close</th><th>6M Ret</th><th>12M Ret</th><th>Vol (Ann)</th>
                  <th>Z-Score</th><th>60d Med Val</th><th>Flags</th><th>Held</th>
                </tr>
              </thead>
              <tbody>
                {shortlist.map((row) => (
                  <tr key={row.symbol}>
                    <td className="num">{row.rank}</td>
                    <td>
                      <button type="button" className="v3-btn" onClick={() => onInspectStock(row.symbol)}>
                        <strong>{row.symbol}</strong>
                      </button>
                    </td>
                    <td className="num">{row.close != null ? `₹${row.close}` : '—'}</td>
                    <td className="num">{row.r6_pct != null ? `${row.r6_pct}%` : '—'}</td>
                    <td className="num">{row.r12_pct != null ? `${row.r12_pct}%` : '—'}</td>
                    <td className="num">{row.vol_pct != null ? `${row.vol_pct}%` : '—'}</td>
                    <td className="num">{row.score ?? '—'}</td>
                    <td className="num">₹{row.median_val_cr} Cr</td>
                    <td><code>{row.flags}</code></td>
                    <td className="num">{row.held_qty || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Operations Summary Strip */}
      <div className="v3-card" style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 10 }}>
        <span>
          Hash Chain: <DataStatusPill state={ops.chain_valid ? 'PASS' : 'FAILED'} label={`${ops.chain_length ?? 0} Links`} />
        </span>
        <button type="button" className="v3-btn" onClick={() => navigate('/system')}>View System Health &amp; Logs →</button>
      </div>

      <RunProvenanceBar envelope={envelope} />
    </div>
  );
}
