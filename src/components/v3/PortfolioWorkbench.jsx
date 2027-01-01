import React, { useEffect, useState } from 'react';
import {
  getPortfolioSummary,
  importPortfolioFills,
  runPortfolioScenario,
} from '../../v3Api.js';
import {
  CriticalGateBanner,
  DataStatusPill,
  KpiTile,
  RunProvenanceBar,
} from './Primitives.jsx';

const formatInr = (val) => {
  if (val == null || Number.isNaN(Number(val))) return 'UNAVAILABLE';
  return `₹${Number(val).toLocaleString('en-IN', { maximumFractionDigits: 2 })}`;
};

export default function PortfolioWorkbench({ navigate, showAdvanced = false }) {
  const [envelope, setEnvelope] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [uploading, setUploading] = useState(false);
  const [importMessage, setImportMessage] = useState('');
  const [shockPct, setShockPct] = useState(-10);
  const [scenarioEnvelope, setScenarioEnvelope] = useState(null);
  const [scenarioLoading, setScenarioLoading] = useState(false);
  const [filterMode, setFilterMode] = useState('ALL');
  const [advisorMode, setAdvisorMode] = useState('investor');

  const loadPortfolio = (overrideMode = advisorMode) => {
    setLoading(true);
    setError('');
    getPortfolioSummary(overrideMode)
      .then((res) => setEnvelope(res))
      .catch((err) => {
        setError(err.status === 401
          ? 'Operator token required in hosted mode. Configure session token in Settings.'
          : err.message);
      })
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    loadPortfolio(advisorMode);
  }, [advisorMode]);

  const handleFileChange = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    setImportMessage('');
    setError('');
    try {
      const res = await importPortfolioFills(file);
      const count = res?.payload?.imported ?? res?.payload?.positions_count ?? 'CSV';
      setImportMessage(`Imported fills successfully (${count}). Portfolio rebuilt from fills.`);
      loadPortfolio(advisorMode);
    } catch (err) {
      setError(err.message || 'CSV import failed');
    } finally {
      setUploading(false);
      e.target.value = '';
    }
  };

  const handleRunScenario = async (e) => {
    e.preventDefault();
    setScenarioLoading(true);
    setError('');
    try {
      const res = await runPortfolioScenario(Number(shockPct));
      setScenarioEnvelope(res);
    } catch (err) {
      setError(err.message || 'Scenario run failed');
    } finally {
      setScenarioLoading(false);
    }
  };

  const p = envelope?.payload || {};
  const holdings = p.holdings || [];
  const navHistory = p.nav_history || [];
  const recon = p.reconciliation || null;
  const scenario = scenarioEnvelope?.payload || null;

  const totalInvested = holdings.reduce((s, h) => s + ((Number(h.qty) || 0) * (Number(h.avg_cost) || 0)), 0);
  const exitCount = holdings.filter((h) => {
    const a = String(h.advice?.action || '');
    return a.includes('EXIT') || a.includes('SWITCH');
  }).length;
  const profitCount = holdings.filter((h) => {
    const a = String(h.advice?.action || '');
    return a.includes('BOOK') || a.includes('TRAIL');
  }).length;
  const shownHoldings = filterMode === 'ACTION'
    ? holdings.filter((h) => {
        const a = String(h.advice?.action || '');
        return a.includes('EXIT') || a.includes('SWITCH') || a.includes('BOOK') || a.includes('TRAIL');
      })
    : holdings;

  return (
    <div>
      <div className="v3-card-head">
        <div>
          <h1 style={{ margin: 0, fontSize: '1.3rem' }}>My Portfolio &amp; Exit / Hold Advisor</h1>
          <div className="v3-muted">
            Upload your Groww / broker PDF, Excel, or CSV statement for live prices and per-stock Cut-Loss, Profit-Booking &amp; Hold calls.
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <select
            aria-label="Portfolio strategy style"
            className="v3-btn"
            value={advisorMode}
            onChange={(e) => setAdvisorMode(e.target.value)}
          >
            <option value="investor">Core Investor (Hold Quality &amp; ETFs)</option>
            <option value="swing">Strict Swing Trader (-7% Stop Rule)</option>
          </select>
          <label className="v3-btn primary" style={{ display: 'inline-block' }}>
            {uploading ? 'Importing...' : 'Import Statement (PDF / Excel / CSV)'}
            <input
              type="file"
              accept=".pdf,.csv,.xlsx,.xls,application/pdf,text/csv"
              onChange={handleFileChange}
              disabled={uploading}
              style={{ display: 'none' }}
            />
          </label>
          <button type="button" className="v3-btn" onClick={() => loadPortfolio(advisorMode)} disabled={loading}>
            Refresh Live Prices
          </button>
        </div>
      </div>

      {envelope && (envelope.status === 'UNAVAILABLE' || envelope?.data_quality?.state === 'NO_TRADE') && (
        <CriticalGateBanner dataQuality={envelope?.data_quality} status={envelope?.status} asOf={envelope?.as_of} />
      )}

      {error && (
        <div className="v3-banner critical" role="alert">
          <strong>{error}</strong>{' '}
          {error.includes('Settings') && (
            <button type="button" className="v3-btn" onClick={() => navigate('/settings')}>
              Open Settings →
            </button>
          )}
        </div>
      )}
      {importMessage && (
        <div className="v3-card" style={{ borderColor: 'var(--status-green-border)' }}>
          <DataStatusPill state="PASS" label={importMessage} />
        </div>
      )}

      {loading && <div className="v3-card v3-muted">Loading portfolio ledger...</div>}

      {!loading && !error && (
        <>
          <div className="v3-grid-4">
            <KpiTile label="Current Portfolio Value" value={formatInr(p.nav)} sub={`${p.positions_count ?? holdings.length} open positions`} />
            <KpiTile label="Total Invested" value={totalInvested > 0 ? formatInr(totalInvested) : formatInr(p.equity_value)} sub="Cost basis across holdings" />
            <KpiTile
              label="Unrealised P&L"
              value={formatInr(p.unrealised_pnl)}
              sub={totalInvested > 0 ? `${((Number(p.unrealised_pnl || 0) / totalInvested) * 100).toFixed(2)}% overall return` : `Realised: ${formatInr(p.realised_pnl)}`}
              status={p.unrealised_pnl == null ? 'UNAVAILABLE' : p.unrealised_pnl >= 0 ? 'PASS' : 'FAILED'}
            />
            <KpiTile
              label="Action Signals"
              value={`${exitCount + profitCount} Flagged`}
              sub={`${exitCount} Cut-Loss Review · ${profitCount} Winner Trim/Trail`}
              status={exitCount > 0 ? 'FAILED' : 'PASS'}
            />
          </div>

          <div className="v3-card">
            <div className="v3-card-head">
              <h2 className="v3-card-title">Live Holdings &amp; Advisor Calls ({shownHoldings.length} of {holdings.length})</h2>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                <button
                  type="button"
                  className={`v3-btn ${filterMode === 'ALL' ? 'primary' : ''}`}
                  onClick={() => setFilterMode('ALL')}
                >
                  All ({holdings.length})
                </button>
                <button
                  type="button"
                  className={`v3-btn ${filterMode === 'ACTION' ? 'primary' : ''}`}
                  onClick={() => setFilterMode('ACTION')}
                >
                  Action Needed ({exitCount + profitCount})
                </button>
              </div>
            </div>
            {holdings.length === 0 ? (
              <div className="v3-muted">
                No holdings uploaded yet. Import a Groww/broker <strong>.pdf</strong>, <strong>.xlsx</strong>, or <strong>.csv</strong> statement to get live <strong>Hold / Book Profit / Exit</strong> guidance for each stock.
              </div>
            ) : (
              <div className="v3-table-wrap">
                <table className="v3-table">
                  <thead>
                    <tr>
                      <th>Symbol</th>
                      <th>Qty</th>
                      <th>Avg Cost</th>
                      <th>Live Price</th>
                      <th>Market Value</th>
                      <th>Unrealised P&amp;L</th>
                      <th>Advisor Call</th>
                      <th>Stop / Target</th>
                      <th>Why</th>
                    </tr>
                  </thead>
                  <tbody>
                    {shownHoldings.map((h) => (
                      <tr key={h.symbol}>
                        <td>
                          <button
                            type="button"
                            className="v3-btn"
                            onClick={() => navigate(`/stocks/${encodeURIComponent(h.symbol)}`)}
                          >
                            <strong>{h.symbol}</strong>
                          </button>
                        </td>
                        <td className="num">{h.qty}</td>
                        <td className="num">{formatInr(h.avg_cost)}</td>
                        <td className="num">{h.last_close != null ? formatInr(h.last_close) : 'UNAVAILABLE'}</td>
                        <td className="num">{formatInr(h.market_value)}</td>
                        <td className="num">
                          {h.unrealised_pnl != null ? (
                            <span style={{ color: h.unrealised_pnl >= 0 ? 'var(--status-green)' : 'var(--status-red)', fontWeight: 600 }}>
                              {formatInr(h.unrealised_pnl)} ({h.unrealised_pct}%)
                            </span>
                          ) : 'UNAVAILABLE'}
                        </td>
                        <td>
                          <DataStatusPill
                            state={h.advice?.severity || 'EOD'}
                            label={h.advice?.action || 'HOLD'}
                          />
                        </td>
                        <td className="num" style={{ fontSize: '0.78rem' }}>
                          {h.advice?.stop_price ? `SL ₹${h.advice.stop_price}` : '—'}
                          {h.advice?.target_price ? ` · T ₹${h.advice.target_price}` : ''}
                        </td>
                        <td style={{ fontSize: '0.78rem', color: 'var(--text-secondary)' }}>
                          {h.advice?.reason || `${h.tax_bucket || 'STCG'} (${h.holding_days ?? '—'}d)`}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <div className="v3-grid-2">
            <div className="v3-card">
              <div className="v3-card-head">
                <h2 className="v3-card-title">Stress / What-If Scenario Engine</h2>
                <DataStatusPill state="EOD" label="Python Risk Engine" />
              </div>
              <form onSubmit={handleRunScenario} style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', marginBottom: 12 }}>
                <label className="v3-muted" htmlFor="shock-input">
                  Market Shock (%):
                </label>
                <input
                  id="shock-input"
                  type="number"
                  step="1"
                  min="-50"
                  max="50"
                  value={shockPct}
                  onChange={(e) => setShockPct(e.target.value)}
                  className="v3-search-input num"
                  style={{ width: 96 }}
                />
                <button type="submit" className="v3-btn primary" disabled={scenarioLoading}>
                  {scenarioLoading ? 'Running...' : 'Simulate Portfolio Shock'}
                </button>
              </form>
              {scenario ? (
                <div>
                  <div className="v3-grid-2" style={{ marginBottom: 8 }}>
                    <div>
                      <div className="v3-muted">Current NAV</div>
                      <div className="num" style={{ fontWeight: 700 }}>{formatInr(scenario.current_nav)}</div>
                    </div>
                    <div>
                      <div className="v3-muted">Shocked NAV ({scenario.scenario})</div>
                      <div className="num" style={{ fontWeight: 700 }}>{formatInr(scenario.shocked_nav)}</div>
                    </div>
                  </div>
                  <div className="v3-muted">
                    Estimated NAV Impact: <strong className="num">{formatInr(scenario.nav_impact_inr)} ({scenario.nav_impact_pct}%)</strong>
                  </div>
                </div>
              ) : (
                <div className="v3-muted">Run a beta-weighted market shock to inspect single-position and total-NAV impact.</div>
              )}
            </div>

            <div className="v3-card">
              <div className="v3-card-head">
                <h2 className="v3-card-title">Order Sheet vs Fills Reconciliation</h2>
                <DataStatusPill state={recon ? (recon.clean ? 'PASS' : 'EXITS_ONLY') : 'UNAVAILABLE'} />
              </div>
              {!recon ? (
                <div className="v3-muted">No pending order sheet comparison found for latest rebalance session.</div>
              ) : (
                <div>
                  <div className="v3-muted" style={{ marginBottom: 8 }}>
                    Matched orders: <strong className="num">{recon.matched_count}</strong> · Status:{' '}
                    <strong>{recon.clean ? 'Clean' : `${(recon.issues || []).length} discrepancy item(s)`}</strong>
                  </div>
                  {(recon.issues || []).length > 0 && (
                    <ul style={{ margin: '0 0 0 18px', fontSize: '0.84rem' }}>
                      {recon.issues.map((iss, idx) => (
                        <li key={`${iss.symbol}-${idx}`}>
                          <code>{iss.symbol}</code> [{iss.type}]: {iss.detail}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </div>
          </div>

          {navHistory.length > 0 && (
            <div className="v3-card">
              <h2 className="v3-card-title" style={{ marginBottom: 10 }}>Historical NAV Snapshots</h2>
              <div className="v3-table-wrap">
                <table className="v3-table">
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>NAV</th>
                      <th>Cash</th>
                      <th>Exposure</th>
                      <th>Drawdown</th>
                    </tr>
                  </thead>
                  <tbody>
                    {navHistory.slice(-15).reverse().map((row) => (
                      <tr key={row.date}>
                        <td className="num">{row.date}</td>
                        <td className="num">{formatInr(row.nav)}</td>
                        <td className="num">{formatInr(row.cash)}</td>
                        <td className="num">{row.exposure != null ? `${(Number(row.exposure) * 100).toFixed(1)}%` : '—'}</td>
                        <td className="num">{row.drawdown != null ? `${(Number(row.drawdown) * 100).toFixed(2)}%` : '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {showAdvanced && <RunProvenanceBar envelope={envelope} />}
        </>
      )}
    </div>
  );
}
