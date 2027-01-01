import React from 'react';
import { CriticalGateBanner, DataStatusPill, KpiTile, RunProvenanceBar } from './Primitives.jsx';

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
  const changes = payload.what_changed || [];
  const actions = payload.action_centre || [];

  const regimeMood = regime.trend_state === 'ON'
    ? 'BULLISH'
    : regime.trend_state === 'OFF'
      ? 'CAUTION'
      : regime.trend_state || 'UNKNOWN';

  return (
    <div>
      <div className="v3-card-head">
        <div>
          <h1 style={{ margin: 0, fontSize: '1.3rem' }}>Today&apos;s Market</h1>
          <div className="v3-muted">Live NSE market mood, top swing picks, and your portfolio snapshot.</div>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" className="v3-btn" onClick={onRefresh} disabled={loading}>
            {loading ? 'Refreshing...' : 'Refresh'}
          </button>
          <button type="button" className="v3-btn primary" onClick={() => navigate('/discover')}>
            Browse Top Picks →
          </button>
        </div>
      </div>

      {/* Show banner only when data actually failed / offline */}
      {envelope && (envelope.status === 'UNAVAILABLE' || envelope?.data_quality?.state === 'NO_TRADE') && (
        <CriticalGateBanner dataQuality={envelope?.data_quality} status={envelope?.status} asOf={envelope?.as_of} />
      )}

      {/* Row 1: 4 Simple Investor KPI Cards */}
      <div className="v3-grid-4">
        <KpiTile
          label="NIFTY 50"
          value={pulse.nifty50 ? Number(pulse.nifty50).toLocaleString('en-IN') : 'UNAVAILABLE'}
          sub={pulse.nifty50_change_pct != null ? `${pulse.nifty50_change_pct >= 0 ? '+' : ''}${pulse.nifty50_change_pct}% today` : 'Benchmark Index'}
          status={pulse.nifty50 ? (pulse.nifty50_change_pct >= 0 ? 'PASS' : 'WARN') : 'UNAVAILABLE'}
        />
        <KpiTile
          label="Market Mood"
          value={regimeMood}
          sub={pulse.breadth_pct != null ? `${pulse.breadth_pct}% bluechips positive` : 'Trend & breadth'}
          status={regime.trend_state}
        />
        <KpiTile
          label="India VIX"
          value={pulse.india_vix != null ? Number(pulse.india_vix).toFixed(2) : 'UNAVAILABLE'}
          sub={pulse.india_vix != null && pulse.india_vix < 16 ? 'Calm volatility' : 'Market volatility gauge'}
          status={pulse.india_vix != null ? 'EOD' : 'UNAVAILABLE'}
        />
        <KpiTile
          label="My Portfolio"
          value={port.nav ? `₹${Number(port.nav).toLocaleString('en-IN')}` : 'No Holdings'}
          sub={port.positions_count ? `${port.positions_count} stock(s) tracked` : 'Upload CSV to track'}
          status={port.unrealised_pnl < 0 ? 'FAILED' : 'PASS'}
          onClick={() => navigate('/portfolio')}
        />
      </div>

      {regime.rule_explanation && (
        <div className="v3-card" style={{ padding: '10px 14px' }}>
          <strong style={{ fontSize: '0.88rem' }}>Market Takeaway:</strong>{' '}
          <span style={{ fontSize: '0.88rem', color: 'var(--text-secondary)' }}>{regime.rule_explanation}</span>
        </div>
      )}

      {/* Top Buy / Swing Picks Table */}
      <div className="v3-card">
        <div className="v3-card-head">
          <h2 className="v3-card-title">Today&apos;s Top Stock Picks</h2>
          <button type="button" className="v3-btn" onClick={() => navigate('/discover')}>Full Screener →</button>
        </div>
        {loading && shortlist.length === 0 ? (
          <div className="v3-muted">Scanning live NSE stocks...</div>
        ) : shortlist.length === 0 ? (
          <div className="v3-muted">No live picks loaded right now. Try refreshing or searching any symbol above.</div>
        ) : (
          <div className="v3-table-wrap">
            <table className="v3-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Stock</th>
                  <th>Price</th>
                  <th>Change</th>
                  <th>Signal / Setup</th>
                  <th>Score</th>
                  <th>Target 1 / Stop</th>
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
                      {row.name && <div className="v3-muted" style={{ fontSize: '0.74rem' }}>{row.name}</div>}
                    </td>
                    <td className="num">{row.close != null ? `₹${row.close}` : '—'}</td>
                    <td className="num">
                      {row.change_pct != null ? (
                        <span style={{ color: row.change_pct >= 0 ? 'var(--status-green)' : 'var(--status-red)', fontWeight: 600 }}>
                          {row.change_pct >= 0 ? '+' : ''}{row.change_pct}%
                        </span>
                      ) : `${row.r6_pct ?? '—'}% (6M)`}
                    </td>
                    <td>
                      <DataStatusPill
                        state={row.trade_worthy || String(row.flags || '').includes('BUY') ? 'PASS' : 'EOD'}
                        label={row.setup || row.flags || 'WATCH'}
                      />
                    </td>
                    <td className="num"><strong>{row.score ?? '—'}</strong></td>
                    <td className="num" style={{ fontSize: '0.8rem' }}>
                      {row.t1 ? `T1 ₹${row.t1}` : '—'} {row.stop ? `/ SL ₹${row.stop}` : ''}
                    </td>
                    <td>
                      <button
                        type="button"
                        className="v3-btn primary"
                        onClick={() => navigate(`/stocks/${encodeURIComponent(row.symbol)}`)}
                      >
                        Chart →
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Actionable Setups + Latest Market Headlines */}
      <div className="v3-grid-2">
        <div className="v3-card">
          <div className="v3-card-head">
            <h2 className="v3-card-title">Ready Buy Setups</h2>
            <DataStatusPill state={actions.length ? 'PASS' : 'NEUTRAL'} label={`${actions.length} Ideas`} />
          </div>
          {actions.length === 0 ? (
            <div className="v3-muted">No fresh breakout triggers right now — browse Top Picks for watchlist candidates.</div>
          ) : (
            <div className="v3-table-wrap">
              <table className="v3-table">
                <thead>
                  <tr><th>Stock</th><th>Entry</th><th>Stop</th><th>Target 1</th><th>Setup</th></tr>
                </thead>
                <tbody>
                  {actions.slice(0, 6).map((o) => (
                    <tr key={`${o.symbol}-${o.side}`}>
                      <td><button type="button" className="v3-btn" onClick={() => navigate(`/stocks/${o.symbol}`)}><strong>{o.symbol}</strong></button></td>
                      <td className="num">{o.limit_price ? `₹${o.limit_price}` : '—'}</td>
                      <td className="num">{o.stop ? `₹${o.stop}` : '—'}</td>
                      <td className="num">{o.t1 ? `₹${o.t1}` : '—'}</td>
                      <td style={{ fontSize: '0.8rem' }}>{o.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="v3-card">
          <div className="v3-card-head">
            <h2 className="v3-card-title">Market News &amp; Catalysts</h2>
            {showAdvanced && <button type="button" className="v3-btn" onClick={() => navigate('/intelligence')}>Full Feed →</button>}
          </div>
          {changes.length === 0 ? (
            <div className="v3-muted">No recent headlines fetched right now.</div>
          ) : (
            <ul style={{ margin: 0, paddingLeft: 18, fontSize: '0.86rem' }}>
              {changes.slice(0, 6).map((ev) => (
                <li key={ev.event_id} style={{ marginBottom: 8 }}>
                  <strong>{ev.title}</strong>
                  <div className="v3-muted" style={{ fontSize: '0.75rem' }}>{ev.source} · {ev.date}</div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      {showAdvanced && <RunProvenanceBar envelope={envelope} />}
    </div>
  );
}
