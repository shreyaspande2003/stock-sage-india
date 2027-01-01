import React, { useEffect, useState } from 'react';
import { getStrategies, launchBacktest } from '../../v3Api.js';
import { DataStatusPill, KpiTile, RunProvenanceBar } from './Primitives.jsx';

export default function StrategyLab({ navigate }) {
  const [envelope, setEnvelope] = useState(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [nTop, setNTop] = useState(20);
  const [runOutcome, setRunOutcome] = useState(null);
  const [error, setError] = useState('');

  const load = () => {
    setLoading(true);
    setError('');
    getStrategies()
      .then((res) => setEnvelope(res))
      .catch((err) => setError(err.message || 'Failed to load Strategy Lab'))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    load();
  }, []);

  const handleRunBacktest = async (e) => {
    e.preventDefault();
    setRunning(true);
    setError('');
    setRunOutcome(null);
    try {
      const res = await launchBacktest(Number(nTop) || 20);
      setRunOutcome(res.payload || {});
      load();
    } catch (err) {
      setError(err.status === 401
        ? 'Operator token required to trigger server backtest. Configure session token in Settings.'
        : err.message);
    } finally {
      setRunning(false);
    }
  };

  const s = envelope?.payload || {};
  const sleeves = s.sleeves || [];
  const hypotheses = s.hypotheses || [];
  const gates = s.gates || {};
  const trials = s.trials || [];

  return (
    <div>
      <div className="v3-card-head">
        <div>
          <h1 style={{ margin: 0, fontSize: '1.25rem' }}>Strategy Lab &amp; Pre-Registered Validation</h1>
          <div className="v3-muted">
            Production sleeves, falsifiable hypotheses (H1–H4), promotion gates (G1–G3), and Deflated Sharpe experiment registry.
          </div>
        </div>
        <DataStatusPill state={envelope?.status} />
      </div>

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

      {loading && <div className="v3-card v3-muted">Loading strategy registry...</div>}

      {!loading && (
        <>
          <div className="v3-grid-4">
            <KpiTile label="Registered Sleeves" value={sleeves.length} sub="M · C · S portfolio sleeves" />
            <KpiTile label="Hypotheses" value={hypotheses.length} sub="Pre-registered H1–H4" />
            <KpiTile label="Validation Grid" value={s.grid_size ?? '—'} sub="Total parameter budget" />
            <KpiTile label="Logged Trials" value={s.total_trials ?? trials.length} sub="IS + OOS trial count" />
          </div>

          <div className="v3-grid-2">
            <div className="v3-card">
              <h2 className="v3-card-title" style={{ marginBottom: 10 }}>Portfolio Sleeves</h2>
              <div className="v3-table-wrap">
                <table className="v3-table">
                  <thead>
                    <tr>
                      <th>Sleeve</th>
                      <th>Status</th>
                      <th>Allocation Role</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sleeves.map((sl) => (
                      <tr key={sl.name}>
                        <td><strong>{sl.name}</strong></td>
                        <td><DataStatusPill state={sl.status === 'ACTIVE' ? 'PASS' : 'DELAYED'} label={sl.status} /></td>
                        <td>{sl.allocation}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="v3-card">
              <h2 className="v3-card-title" style={{ marginBottom: 10 }}>Run Costed Walk-Forward Backtest</h2>
              <form onSubmit={handleRunBacktest} style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', marginBottom: 10 }}>
                <label htmlFor="ntop-input" className="v3-muted">Top-N Portfolio Size:</label>
                <input
                  id="ntop-input"
                  type="number"
                  min="5"
                  max="50"
                  value={nTop}
                  onChange={(e) => setNTop(e.target.value)}
                  className="v3-search-input num"
                  style={{ width: 90 }}
                />
                <button type="submit" className="v3-btn primary" disabled={running}>
                  {running ? 'Running Engine...' : 'Run Backtest'}
                </button>
              </form>
              <div className="v3-muted">
                Executes inside Python `stocksage.backtest.engine` using zero-lookahead EOD lake + SEBI/STT/brokerage/slippage cost model.
              </div>
              {runOutcome && (
                <div className="v3-card" style={{ marginTop: 10, marginBottom: 0 }}>
                  {runOutcome.ran ? (
                    <div className="num" style={{ fontSize: '0.84rem' }}>
                      <DataStatusPill state="PASS" label={`Run ${runOutcome.run_id} Complete`} />
                      <div style={{ marginTop: 6 }}>
                        CAGR: <strong>{runOutcome.metrics?.cagr_pct}%</strong> · Max DD: <strong>{runOutcome.metrics?.max_drawdown_pct}%</strong> · Sharpe: <strong>{runOutcome.metrics?.sharpe}</strong> · Turnover: <strong>{runOutcome.metrics?.annual_turnover_pct}%</strong>
                      </div>
                    </div>
                  ) : (
                    <DataStatusPill state="NO_TRADE" label={runOutcome.reason || 'Backtest skipped'} />
                  )}
                </div>
              )}
            </div>
          </div>

          <div className="v3-grid-2">
            <div className="v3-card">
              <h2 className="v3-card-title" style={{ marginBottom: 10 }}>Pre-Registered Hypotheses (H1–H4)</h2>
              {hypotheses.map((h, idx) => (
                <div key={h?.id || idx} style={{ padding: '8px 0', borderBottom: '1px solid var(--border)' }}>
                  <div style={{ fontWeight: 600 }}><code>{h?.id || `H${idx + 1}`}</code> — {String(h?.statement || h?.title || h?.description || JSON.stringify(h))}</div>
                  <div className="v3-muted">Falsification rule: {String(h?.fail_condition || h?.falsification || 'See registry.yaml')}</div>
                </div>
              ))}
            </div>

            <div className="v3-card">
              <h2 className="v3-card-title" style={{ marginBottom: 10 }}>Hard Promotion Gates (G1–G3)</h2>
              {Object.entries(gates).map(([gate, rule]) => (
                <div key={gate} style={{ padding: '8px 0', borderBottom: '1px solid var(--border)' }}>
                  <DataStatusPill state="EOD" label={gate} />{' '}
                  {typeof rule === 'object' && rule !== null ? (
                    <span className="num" style={{ fontSize: '0.8rem', color: 'var(--text-secondary)' }}>
                      {Object.entries(rule).map(([k, v]) => `${k}=${v}`).join(' · ')}
                    </span>
                  ) : (
                    <span style={{ fontSize: '0.85rem' }}>{String(rule)}</span>
                  )}
                </div>
              ))}
            </div>
          </div>

          <div className="v3-card">
            <div className="v3-card-head">
              <h2 className="v3-card-title">Logged Experiments Ledger (`registry.yaml`)</h2>
              <span className="v3-muted">{trials.length} logged run(s)</span>
            </div>
            {trials.length === 0 ? (
              <div className="v3-muted">No experiments recorded yet in `experiments/registry.yaml`. Run a walk-forward study from Strategy Lab or CLI.</div>
            ) : (
              <div className="v3-table-wrap">
                <table className="v3-table">
                  <thead>
                    <tr>
                      <th>Run ID</th>
                      <th>Hypothesis</th>
                      <th>Split</th>
                      <th>Variant</th>
                      <th>Metrics</th>
                      <th>Gate Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {trials.map((t, i) => (
                      <tr key={`${t.run_id || i}-${i}`}>
                        <td className="num"><code>{t.run_id || '—'}</code></td>
                        <td><code>{t.hypothesis_id || '—'}</code></td>
                        <td>{t.split || '—'}</td>
                        <td>{t.variant || '—'}</td>
                        <td className="num" style={{ fontSize: '0.78rem' }}>{JSON.stringify(t.metrics || {})}</td>
                        <td><DataStatusPill state={t.gate_passed ? 'PASS' : 'FAILED'} label={t.gate_passed ? 'GATES PASS' : 'REJECTED'} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <RunProvenanceBar envelope={envelope} />
        </>
      )}
    </div>
  );
}
