import React from 'react';
import { CriticalGateBanner, DataStatusPill, KpiTile, RunProvenanceBar } from './Primitives.jsx';

function verdictState(verdict) {
  const v = String(verdict || '').toUpperCase();
  if (v.includes('BUY') || v.includes('STRONG')) return 'PASS';
  if (v.includes('SELL') || v.includes('EXIT') || v.includes('AVOID')) return 'FAILED';
  return 'DELAYED';
}

export default function CommandCentre({
  envelope,
  loading,
  onRefresh,
  navigate,
  onInspectStock,
  showAdvanced = false,
}) {
  const payload = envelope?.payload || {};
  const pulse = payload.market_pulse || {};
  const regime = pulse.regime || {};
  const port = payload.portfolio_watch || {};
  const shortlist = payload.shortlist || [];
  const avoidList = payload.avoid_list || [];
  const portAlerts = payload.portfolio_alerts || [];
  const globalCues = payload.global_cues || [];
  const changes = payload.what_changed || [];
  const actions = payload.action_centre || [];

  const regimeMood = regime.trend_state === 'ON'
    ? 'BULLISH (BUY MODE)'
    : regime.trend_state === 'OFF'
      ? 'RISK OFF (PROTECT CASH)'
      : regime.trend_state === 'NEUTRAL'
        ? 'CHOPPY (SELECTIVE)'
        : 'UNKNOWN';

  return (
    <div>
      <div className="v3-card-head">
        <div>
          <h1 style={{ margin: 0, fontSize: '1.3rem' }}>Decision Dashboard — What to Buy, Hold &amp; Avoid</h1>
          <div className="v3-muted">
            Synthesizes Global Macro, India Trend/VIX, 5-Pillar Quant Scores, and Exact Entry / Stop / Target Levels.
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" className="v3-btn" onClick={onRefresh} disabled={loading}>
            {loading ? 'Analyzing Market...' : 'Refresh Analysis'}
          </button>
          <button type="button" className="v3-btn primary" onClick={() => navigate('/discover')}>
            Full Screener →
          </button>
        </div>
      </div>

      {envelope && (envelope.status === 'UNAVAILABLE' || envelope?.data_quality?.state === 'NO_TRADE') && (
        <CriticalGateBanner dataQuality={envelope?.data_quality} status={envelope?.status} asOf={envelope?.as_of} />
      )}

      {/* Immediate Portfolio Action Alerts if user has holdings needing Exit / Profit Booking */}
      {portAlerts.length > 0 && (
        <div className="v3-banner critical" role="alert">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
            <strong>PORTFOLIO ACTION REQUIRED ({portAlerts.length} stock(s)):</strong>
            <button type="button" className="v3-btn" onClick={() => navigate('/portfolio')}>Open Portfolio Advisor →</button>
          </div>
          <ul style={{ margin: '6px 0 0 18px', fontSize: '0.85rem' }}>
            {portAlerts.map((h) => (
              <li key={h.symbol}>
                <strong>{h.symbol}</strong>: <strong>{h.advice?.action}</strong> — {h.advice?.reason}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Row 1: Market Regime & Portfolio Decision KPIs */}
      <div className="v3-grid-4">
        <KpiTile
          label="NIFTY 50"
          value={pulse.nifty50 ? Number(pulse.nifty50).toLocaleString('en-IN') : 'UNAVAILABLE'}
          sub={pulse.nifty50_change_pct != null ? `${pulse.nifty50_change_pct >= 0 ? '+' : ''}${pulse.nifty50_change_pct}% today` : 'Benchmark'}
          status={pulse.nifty50 ? (pulse.nifty50_change_pct >= 0 ? 'PASS' : 'WARN') : 'UNAVAILABLE'}
        />
        <KpiTile
          label="Market Verdict"
          value={regimeMood}
          sub={pulse.breadth_pct != null ? `${pulse.breadth_pct}% bluechips healthy` : 'Trend filter'}
          status={regime.trend_state}
        />
        <KpiTile
          label="India VIX"
          value={pulse.india_vix != null ? Number(pulse.india_vix).toFixed(2) : 'UNAVAILABLE'}
          sub={pulse.india_vix != null && pulse.india_vix < 16 ? 'Low fear — setups reliable' : 'Elevated volatility risk'}
          status={pulse.india_vix != null ? 'EOD' : 'UNAVAILABLE'}
        />
        <KpiTile
          label="My Portfolio"
          value={port.nav ? `₹${Number(port.nav).toLocaleString('en-IN')}` : 'No Holdings'}
          sub={port.positions_count ? `${port.positions_count} stocks · P&L ₹${port.unrealised_pnl ?? 0}` : 'Upload CSV for Hold/Exit advice'}
          status={port.unrealised_pnl < 0 ? 'FAILED' : 'PASS'}
          onClick={() => navigate('/portfolio')}
        />
      </div>

      {/* Global Macro Bar + Action Takeaway */}
      <div className="v3-card" style={{ padding: '10px 14px' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12, marginBottom: globalCues.length ? 8 : 0 }}>
          <div>
            <strong style={{ fontSize: '0.88rem' }}>Global &amp; Macro Takeaway:</strong>{' '}
            <span style={{ fontSize: '0.86rem', color: 'var(--text-secondary)' }}>
              {regime.rule_explanation || 'Waiting for live market cues.'}
            </span>
          </div>
        </div>
        {globalCues.length > 0 && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, fontSize: '0.8rem', borderTop: '1px solid var(--border)', paddingTop: 8 }}>
            {globalCues.map((c) => (
              <span key={c.key} className="num">
                <strong>{c.label}:</strong> {c.price != null ? `${c.unit}${c.price}` : '—'}{' '}
                {c.change_pct != null && (
                  <span style={{ color: c.change_pct >= 0 ? 'var(--status-green)' : 'var(--status-red)', fontWeight: 600 }}>
                    ({c.change_pct >= 0 ? '+' : ''}{c.change_pct}%)
                  </span>
                )}
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Buy Now vs Avoid Split */}
      <div className="v3-grid-2">
        <div className="v3-card">
          <div className="v3-card-head">
            <h2 className="v3-card-title">Buy Setups Now (Exact Entry, Stop &amp; Target)</h2>
            <DataStatusPill state={actions.length ? 'PASS' : 'NEUTRAL'} label={`${actions.length} Buy Ideas`} />
          </div>
          {actions.length === 0 ? (
            <div className="v3-muted">No high-conviction breakouts triggered today — stay selective and protect cash.</div>
          ) : (
            <div className="v3-table-wrap">
              <table className="v3-table">
                <thead>
                  <tr><th>Stock</th><th>Buy Zone</th><th>Stop Loss</th><th>Target 1</th><th>Why Right</th><th></th></tr>
                </thead>
                <tbody>
                  {actions.slice(0, 6).map((o) => (
                    <tr key={`${o.symbol}-${o.side}`}>
                      <td><strong>{o.symbol}</strong></td>
                      <td className="num">{o.limit_price ? `₹${o.limit_price}` : '—'}</td>
                      <td className="num" style={{ color: 'var(--status-red)', fontWeight: 600 }}>{o.stop ? `₹${o.stop}` : '—'}</td>
                      <td className="num" style={{ color: 'var(--status-green)', fontWeight: 600 }}>{o.t1 ? `₹${o.t1}` : '—'}</td>
                      <td style={{ fontSize: '0.78rem' }}>{o.whats_right || o.reason}</td>
                      <td>
                        <button type="button" className="v3-btn primary" onClick={() => navigate(`/stocks/${o.symbol}`)}>
                          Verdict →
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="v3-card">
          <div className="v3-card-head">
            <h2 className="v3-card-title">Stocks to Avoid / Stay Cautious On</h2>
            <DataStatusPill state={avoidList.length ? 'FAILED' : 'PASS'} label={avoidList.length ? `${avoidList.length} Weak` : 'Clean'} />
          </div>
          {avoidList.length === 0 ? (
            <div className="v3-muted">No weak breakdown alerts in the tracked bluechip basket right now.</div>
          ) : (
            <div className="v3-table-wrap">
              <table className="v3-table">
                <thead>
                  <tr><th>Stock</th><th>Price</th><th>Score</th><th>What&apos;s Wrong</th><th></th></tr>
                </thead>
                <tbody>
                  {avoidList.map((r) => (
                    <tr key={r.symbol}>
                      <td><strong>{r.symbol}</strong></td>
                      <td className="num">₹{r.close}</td>
                      <td className="num">{r.score}</td>
                      <td style={{ fontSize: '0.78rem', color: 'var(--status-red)' }}>{r.whats_wrong}</td>
                      <td>
                        <button type="button" className="v3-btn" onClick={() => navigate(`/stocks/${r.symbol}`)}>
                          Inspect →
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      {/* Full Ranked Picks */}
      <div className="v3-card">
        <div className="v3-card-head">
          <h2 className="v3-card-title">All Ranked NSE Opportunities</h2>
          <button type="button" className="v3-btn" onClick={() => navigate('/discover')}>Open Screener →</button>
        </div>
        {loading && shortlist.length === 0 ? (
          <div className="v3-muted">Scanning stocks and evaluating Bull/Bear setups...</div>
        ) : shortlist.length === 0 ? (
          <div className="v3-muted">No candidates loaded yet. Search any ticker in the bar above for a full Buy/Sell &amp; What&apos;s Right/Wrong breakdown.</div>
        ) : (
          <div className="v3-table-wrap">
            <table className="v3-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Stock</th>
                  <th>Price</th>
                  <th>Verdict</th>
                  <th>Score</th>
                  <th>Entry / Stop / Target 1</th>
                  <th>Key Signal</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {shortlist.slice(0, 12).map((row) => (
                  <tr key={row.symbol}>
                    <td className="num">{row.rank}</td>
                    <td>
                      <button type="button" className="v3-btn" onClick={() => onInspectStock(row)}>
                        <strong>{row.symbol}</strong>
                      </button>
                    </td>
                    <td className="num">
                      ₹{row.close ?? '—'}{' '}
                      {row.change_pct != null && (
                        <span style={{ fontSize: '0.76rem', color: row.change_pct >= 0 ? 'var(--status-green)' : 'var(--status-red)' }}>
                          ({row.change_pct >= 0 ? '+' : ''}{row.change_pct}%)
                        </span>
                      )}
                    </td>
                    <td><DataStatusPill state={verdictState(row.verdict || row.setup)} label={row.verdict || row.setup || 'WAIT'} /></td>
                    <td className="num"><strong>{row.score ?? '—'}/100</strong></td>
                    <td className="num" style={{ fontSize: '0.79rem' }}>
                      {String(row.verdict || '').includes('BUY') ? 'Buy' : 'Ref'} ₹{row.entry ?? row.close} · SL ₹{row.stop ?? '—'} · T1 ₹{row.t1 ?? '—'}
                    </td>
                    <td style={{ fontSize: '0.78rem', color: 'var(--text-secondary)' }}>{row.whats_right || row.reasons}</td>
                    <td>
                      <button type="button" className="v3-btn primary" onClick={() => navigate(`/stocks/${encodeURIComponent(row.symbol)}`)}>
                        Analyze →
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* News Catalysts */}
      {changes.length > 0 && (
        <div className="v3-card">
          <div className="v3-card-head">
            <h2 className="v3-card-title">Live Market Headlines &amp; Catalysts</h2>
            {showAdvanced && <button type="button" className="v3-btn" onClick={() => navigate('/intelligence')}>Full Feed →</button>}
          </div>
          <ul style={{ margin: 0, paddingLeft: 18, fontSize: '0.84rem' }}>
            {changes.slice(0, 5).map((ev) => (
              <li key={ev.event_id} style={{ marginBottom: 6 }}>
                <strong>{ev.title}</strong> <span className="v3-muted">({ev.source})</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {showAdvanced && <RunProvenanceBar envelope={envelope} />}
    </div>
  );
}
