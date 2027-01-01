import React, { useEffect, useState } from 'react';
import {
  getAlerts,
  getAuthStatus,
  getOperatorToken,
  getResearchNotes,
  getSystemHealth,
  saveResearchNote,
  setOperatorToken,
  updateAlertState,
} from '../../v3Api.js';
import {
  CriticalGateBanner,
  DataStatusPill,
  KpiTile,
  RunProvenanceBar,
} from './Primitives.jsx';

export function AlertsCentre({ navigate, onAlertsChanged }) {
  const [envelope, setEnvelope] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = () => {
    setLoading(true);
    setError('');
    getAlerts()
      .then((res) => {
        setEnvelope(res);
        if (onAlertsChanged) {
          const unread = (res?.payload?.alerts || []).filter((a) => a.state === 'UNREAD').length;
          onAlertsChanged(unread);
        }
      })
      .catch((err) => setError(err.message || 'Failed to load alerts'))
      .finally(() => setLoading(false));
  };

  useEffect(() => { load(); }, []);

  const handleState = async (alertId, state) => {
    setError('');
    try {
      await updateAlertState(alertId, state);
      load();
    } catch (err) {
      setError(err.message || 'Failed to update alert state');
    }
  };

  const alerts = envelope?.payload?.alerts || [];

  return (
    <div>
      <div className="v3-card-head">
        <div>
          <h1 style={{ margin: 0, fontSize: '1.25rem' }}>Alerts &amp; Monitoring Centre</h1>
          <div className="v3-muted">Deduplicated integrity, regime, corporate-action, and risk notifications with explicit state tracking.</div>
        </div>
        <button type="button" className="v3-btn" onClick={load} disabled={loading}>Refresh Alerts</button>
      </div>

      {error && <div className="v3-banner critical" role="alert"><strong>{error}</strong></div>}
      {loading && <div className="v3-card v3-muted">Loading alerts...</div>}

      {!loading && alerts.length === 0 && (
        <div className="v3-card v3-muted">No alerts currently active.</div>
      )}

      {!loading && alerts.map((a) => (
        <div key={a.alert_id} className="v3-card">
          <div className="v3-card-head">
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
              <DataStatusPill state={a.severity === 'CRITICAL' ? 'NO_TRADE' : a.severity === 'WARN' ? 'STALE' : 'EOD'} label={a.severity} />
              <strong>{a.title}</strong>
              <span className="v3-pill neutral">{a.category}</span>
            </div>
            <DataStatusPill state={a.state === 'UNREAD' ? 'FAILED' : 'PASS'} label={a.state} />
          </div>
          <p style={{ margin: '0 0 8px 0', fontSize: '0.86rem', color: 'var(--text-secondary)' }}>{a.why_relevant}</p>
          <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {(a.affected_symbols || []).map((sym) => (
                <button key={sym} type="button" className="v3-btn" onClick={() => navigate(`/stocks/${encodeURIComponent(sym)}`)}>
                  {sym}
                </button>
              ))}
            </div>
            <div style={{ display: 'flex', gap: 6 }}>
              {['ACKNOWLEDGED', 'MUTED', 'SNOOZED'].map((st) => (
                <button
                  key={st}
                  type="button"
                  className="v3-btn"
                  disabled={a.state === st}
                  onClick={() => handleState(a.alert_id, st)}
                >
                  {st}
                </button>
              ))}
            </div>
          </div>
        </div>
      ))}

      <RunProvenanceBar envelope={envelope} />
    </div>
  );
}

export function ResearchLibrary({ navigate }) {
  const [envelope, setEnvelope] = useState(null);
  const [title, setTitle] = useState('');
  const [symbol, setSymbol] = useState('');
  const [tags, setTags] = useState('');
  const [body, setBody] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const load = () => {
    getResearchNotes()
      .then((res) => setEnvelope(res))
      .catch((err) => setError(err.message || 'Failed to load research notes'));
  };

  useEffect(() => { load(); }, []);

  const handleSave = async (e) => {
    e.preventDefault();
    if (!title.trim() || !body.trim()) return;
    setSaving(true);
    setError('');
    try {
      const res = await saveResearchNote({
        title: title.trim(),
        symbol: symbol.trim().toUpperCase(),
        tags: tags.trim(),
        body: body.trim(),
      });
      setEnvelope(res);
      setTitle('');
      setSymbol('');
      setTags('');
      setBody('');
    } catch (err) {
      setError(err.message || 'Failed to save note');
    } finally {
      setSaving(false);
    }
  };

  const notes = envelope?.payload?.notes || [];

  return (
    <div>
      <div className="v3-card-head">
        <div>
          <h1 style={{ margin: 0, fontSize: '1.25rem' }}>Research Library &amp; Thesis Notes</h1>
          <div className="v3-muted">Server-persisted investment theses, catalyst trackers, and post-mortem logs in SQLite.</div>
        </div>
        <DataStatusPill state={envelope?.status} />
      </div>

      {error && <div className="v3-banner critical" role="alert"><strong>{error}</strong></div>}

      <div className="v3-grid-2">
        <div className="v3-card">
          <h2 className="v3-card-title" style={{ marginBottom: 10 }}>New Thesis / Note</h2>
          <form onSubmit={handleSave} style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <input
              type="text"
              placeholder="Title (e.g. TCS Q3 Margin Thesis)"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="v3-search-input"
              style={{ width: '100%' }}
              required
            />
            <div style={{ display: 'flex', gap: 8 }}>
              <input
                type="text"
                placeholder="Symbol (optional, e.g. TCS)"
                value={symbol}
                onChange={(e) => setSymbol(e.target.value)}
                className="v3-search-input"
                style={{ flex: 1 }}
              />
              <input
                type="text"
                placeholder="Tags (comma separated)"
                value={tags}
                onChange={(e) => setTags(e.target.value)}
                className="v3-search-input"
                style={{ flex: 1 }}
              />
            </div>
            <textarea
              rows={5}
              placeholder="Write falsifiable thesis, key risk triggers, or post-trade learnings..."
              value={body}
              onChange={(e) => setBody(e.target.value)}
              style={{
                width: '100%',
                padding: 10,
                borderRadius: 6,
                border: '1px solid var(--border-strong)',
                background: 'var(--bg-page)',
                color: 'var(--text-primary)',
                fontFamily: 'inherit',
              }}
              required
            />
            <button type="submit" className="v3-btn primary" disabled={saving}>
              {saving ? 'Saving to SQLite...' : 'Save Note'}
            </button>
          </form>
        </div>

        <div className="v3-card">
          <h2 className="v3-card-title" style={{ marginBottom: 10 }}>Saved Research Notes ({notes.length})</h2>
          {notes.length === 0 ? (
            <div className="v3-muted">No notes stored yet.</div>
          ) : (
            notes.map((n) => (
              <div key={n.note_id} style={{ padding: '10px 0', borderBottom: '1px solid var(--border)' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                  <strong>{n.title}</strong>
                  {n.symbol && (
                    <button type="button" className="v3-btn" onClick={() => navigate(`/stocks/${encodeURIComponent(n.symbol)}`)}>
                      {n.symbol}
                    </button>
                  )}
                </div>
                <p style={{ margin: '6px 0', fontSize: '0.84rem', color: 'var(--text-secondary)', whiteSpace: 'pre-wrap' }}>{n.body}</p>
                <div className="v3-muted" style={{ fontSize: '0.75rem' }}>
                  Updated: <span className="num">{n.updated_at?.slice(0, 19)}</span> · Tags: {Array.isArray(n.tags) ? (n.tags.join(', ') || 'none') : (n.tags || 'none')}
                </div>
              </div>
            ))
          )}
        </div>
      </div>

      <RunProvenanceBar envelope={envelope} />
    </div>
  );
}

export function SystemHealth({ navigate }) {
  const [envelope, setEnvelope] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    setLoading(true);
    getSystemHealth()
      .then((res) => setEnvelope(res))
      .catch((err) => setError(err.status === 401
        ? 'Operator token required in hosted mode. Configure session token in Settings.'
        : err.message))
      .finally(() => setLoading(false));
  }, []);

  const sys = envelope?.payload || {};
  const counts = sys.lake_counts || {};
  const chain = sys.chain || {};
  const checks = envelope?.data_quality?.checks || [];
  const runs = sys.runs || [];

  return (
    <div>
      <div className="v3-card-head">
        <div>
          <h1 style={{ margin: 0, fontSize: '1.25rem' }}>Data Pipeline &amp; System Health</h1>
          <div className="v3-muted">Data lake coverage, audit hash-chain verification, quality checks, and pipeline run history.</div>
        </div>
        <DataStatusPill state={envelope?.status} />
      </div>

      <CriticalGateBanner dataQuality={envelope?.data_quality} status={envelope?.status} asOf={envelope?.as_of} />

      {error && (
        <div className="v3-banner critical" role="alert">
          <strong>{error}</strong>{' '}
          {error.includes('Settings') && (
            <button type="button" className="v3-btn" onClick={() => navigate('/settings')}>Open Settings →</button>
          )}
        </div>
      )}

      {loading && <div className="v3-card v3-muted">Checking lake &amp; hash chain...</div>}

      {!loading && !error && (
        <>
          <div className="v3-grid-4">
            <KpiTile label="Raw Bar Rows" value={counts.bars_raw ?? 0} sub="Parquet bars_raw" />
            <KpiTile label="Corp Actions" value={counts.corp_actions ?? 0} sub="Splits & bonuses" />
            <KpiTile label="Index Levels" value={counts.index_levels ?? 0} sub="NIFTY50 / VIX rows" />
            <KpiTile
              label="Audit Hash Chain"
              value={chain.valid ? 'VALID' : 'BROKEN'}
              sub={`Length: ${chain.length ?? 0}`}
              status={chain.valid ? 'PASS' : 'FAILED'}
            />
          </div>

          <div className="v3-grid-2">
            <div className="v3-card">
              <h2 className="v3-card-title" style={{ marginBottom: 10 }}>EOD Quality Gate Checks</h2>
              {checks.length === 0 ? (
                <div className="v3-muted">No quality check records returned.</div>
              ) : (
                <table className="v3-table">
                  <thead>
                    <tr>
                      <th>Check</th>
                      <th>Result</th>
                      <th>Detail</th>
                    </tr>
                  </thead>
                  <tbody>
                    {checks.map((c) => (
                      <tr key={c.name}>
                        <td><code>{c.name}</code></td>
                        <td><DataStatusPill state={c.passed ? 'PASS' : 'FAILED'} label={c.passed ? 'PASS' : 'FAIL'} /></td>
                        <td style={{ fontSize: '0.82rem' }}>{c.message}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>

            <div className="v3-card">
              <h2 className="v3-card-title" style={{ marginBottom: 10 }}>Pipeline Run History</h2>
              {runs.length === 0 ? (
                <div className="v3-muted">No SQLite job runs recorded yet.</div>
              ) : (
                <div className="v3-table-wrap">
                  <table className="v3-table">
                    <thead>
                      <tr>
                        <th>Run ID</th>
                        <th>Commit</th>
                        <th>Started</th>
                        <th>Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {runs.map((r) => (
                        <tr key={r.run_id}>
                          <td className="num"><code>{r.run_id}</code></td>
                          <td className="num"><code>{r.git_commit?.slice(0, 7)}</code></td>
                          <td className="num">{r.started?.slice(0, 19)}</td>
                          <td><DataStatusPill state={r.status === 'SUCCESS' ? 'PASS' : 'FAILED'} label={r.status} /></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>

          <RunProvenanceBar envelope={envelope} />
        </>
      )}
    </div>
  );
}

export function SettingsView({ theme, onToggleTheme, density, onToggleDensity, showAdvanced, onToggleAdvanced }) {
  const [authInfo, setAuthInfo] = useState(null);
  const [tokenInput, setTokenInput] = useState(getOperatorToken());
  const [savedFlag, setSavedFlag] = useState(false);

  const loadAuth = () => {
    getAuthStatus().then(setAuthInfo).catch(() => setAuthInfo(null));
  };

  useEffect(() => {
    loadAuth();
  }, []);

  const handleSaveToken = (e) => {
    e.preventDefault();
    setOperatorToken(tokenInput);
    setSavedFlag(true);
    loadAuth();
    setTimeout(() => setSavedFlag(false), 2000);
  };

  return (
    <div>
      <div className="v3-card-head">
        <div>
          <h1 style={{ margin: 0, fontSize: '1.25rem' }}>Settings &amp; Security Controls</h1>
          <div className="v3-muted">
            API keys remain server-side only (zero browser storage). Operator token stays strictly in page memory.
          </div>
        </div>
        <DataStatusPill state="PASS" label="Zero Client Keys" />
      </div>

      <div className="v3-grid-2">
        <div className="v3-card">
          <h2 className="v3-card-title" style={{ marginBottom: 10 }}>Appearance &amp; Research Density</h2>
          <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
            <button type="button" className="v3-btn primary" onClick={onToggleTheme}>
              Theme: {theme === 'light' ? 'Light Research (Default)' : 'Dark Slate Research'}
            </button>
            <button type="button" className="v3-btn" onClick={onToggleDensity}>
              Table Density: {density === 'compact' ? 'Compact (12px)' : 'Readable (13px)'}
            </button>
            {onToggleAdvanced && (
              <button type="button" className="v3-btn" onClick={onToggleAdvanced}>
                Advanced Quant Tabs: {showAdvanced ? 'Visible' : 'Hidden (Simple Mode)'}
              </button>
            )}
          </div>
          <div className="v3-muted" style={{ marginTop: 12 }}>
            Server Env Flags: AI Provider <strong>{authInfo?.ai_env_configured ? 'Configured' : 'Not Configured'}</strong> · Telegram{' '}
            <strong>{authInfo?.telegram_env_configured ? 'Configured' : 'Not Configured'}</strong>
          </div>
        </div>

        <div className="v3-card">
          <h2 className="v3-card-title" style={{ marginBottom: 10 }}>Hosted Operator Session (§18)</h2>
          <div className="v3-muted" style={{ marginBottom: 10 }}>
            Environment: <strong>{authInfo ? (authInfo.hosted ? 'Hosted Production' : 'Local Workstation') : 'checking...'}</strong> · Auth required:{' '}
            <strong>{authInfo?.auth_required ? 'Yes' : 'No'}</strong> · Status:{' '}
            <DataStatusPill state={authInfo?.authenticated ? 'PASS' : 'FAILED'} label={authInfo?.authenticated ? 'AUTHENTICATED' : 'LOCKED'} />
          </div>
          <form onSubmit={handleSaveToken} style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <input
              type="password"
              placeholder="Paste STOCKSAGE_OPERATOR_TOKEN (memory only)"
              value={tokenInput}
              onChange={(e) => setTokenInput(e.target.value)}
              className="v3-search-input"
              style={{ flex: 1, minWidth: 220 }}
            />
            <button type="submit" className="v3-btn primary">Apply Session Token</button>
            <button
              type="button"
              className="v3-btn"
              onClick={() => {
                setTokenInput('');
                setOperatorToken('');
                loadAuth();
              }}
            >
              Clear
            </button>
          </form>
          {savedFlag && <div className="v3-muted" style={{ marginTop: 6 }}>Session token updated in React memory (never persisted to disk).</div>}
        </div>
      </div>
    </div>
  );
}
