import React, { useEffect, useState } from 'react';
import { getEventStudy, getIntelligenceFeed } from '../../v3Api.js';
import { CriticalGateBanner, DataStatusPill, EvidenceCard, RunProvenanceBar } from './Primitives.jsx';

export function MarketIntelligence({ navigate, onInspectEvent }) {
  const [envelope, setEnvelope] = useState(null);
  const [filterType, setFilterType] = useState('');

  useEffect(() => {
    getIntelligenceFeed().then(setEnvelope).catch(() => {});
  }, []);

  const events = (envelope?.payload?.events || []).filter((e) => !filterType || e.event_type === filterType);
  const transmission = envelope?.payload?.global_transmission || [];

  return (
    <div>
      <div className="v3-card-head">
        <div>
          <h1 style={{ margin: 0, fontSize: '1.25rem' }}>Market Intelligence &amp; Global Transmission</h1>
          <div className="v3-muted">Deduplicated exchange events, regulatory actions, and economic exposure transmission channels (§8 &amp; §10).</div>
        </div>
        <select className="v3-btn" value={filterType} onChange={(e) => setFilterType(e.target.value)}>
          <option value="">All Event Types</option>
          <option value="SPLIT">Split</option>
          <option value="BONUS">Bonus</option>
          <option value="DIVIDEND">Dividend</option>
          <option value="DEMERGER">Demerger</option>
        </select>
      </div>

      <CriticalGateBanner dataQuality={envelope?.data_quality} status={envelope?.status} asOf={envelope?.as_of} />

      <div className="v3-grid-2">
        <div className="v3-card">
          <h2 className="v3-card-title">Global Market Transmission Channels (§10)</h2>
          {transmission.map((t) => (
            <div key={t.channel} style={{ border: '1px solid var(--border)', borderRadius: 6, padding: 10, marginBottom: 10 }}>
              <div className="v3-card-head" style={{ marginBottom: 4 }}>
                <strong>{t.channel}</strong>
                <DataStatusPill state="UNKNOWN" label="Coverage Pending" />
              </div>
              <div style={{ fontSize: '0.84rem' }}>{t.global_event}</div>
              <div className="v3-muted" style={{ marginTop: 4 }}>
                Affected sectors: {t.affected_sectors.join(', ')} · Disconfirmer: {t.disconfirmation}
              </div>
            </div>
          ))}
        </div>

        <div className="v3-card">
          <h2 className="v3-card-title">Exchange &amp; Corporate Event Stream</h2>
          {events.length === 0 ? (
            <div className="v3-muted">No corporate events loaded in data lake yet.</div>
          ) : (
            events.map((ev) => (
              <EvidenceCard
                key={ev.event_id}
                title={ev.facts}
                why={ev.in_portfolio ? 'Holding exposure detected' : 'Market universe event'}
                source={ev.source}
                timestamp={ev.effective_at}
                confidence={ev.confidence}
                tags={[ev.event_type]}
                onOpen={() => (onInspectEvent ? onInspectEvent(ev.event_id) : navigate(`/events/${ev.event_id}`))}
              />
            ))
          )}
        </div>
      </div>

      <RunProvenanceBar envelope={envelope} />
    </div>
  );
}

export function EventStudyWorkspace({ eventId, navigate }) {
  const [envelope, setEnvelope] = useState(null);

  useEffect(() => {
    if (!eventId || eventId === 'latest') return;
    getEventStudy(eventId).then(setEnvelope).catch(() => {});
  }, [eventId]);

  const p = envelope?.payload || {};
  const windows = p.windows || {};

  return (
    <div>
      <div className="v3-card-head">
        <div>
          <h1 style={{ margin: 0, fontSize: '1.25rem' }}>Event Impact Study: <code>{eventId}</code></h1>
          <div className="v3-muted">Empirical benchmark-adjusted abnormal returns mapped strictly to first tradable session (§9.3).</div>
        </div>
        <button type="button" className="v3-btn" onClick={() => navigate('/intelligence')}>← Back to Intelligence</button>
      </div>

      {!p.found ? (
        <div className="v3-card v3-muted">Select any event from Market Intelligence or Command Centre (`CA-SYMBOL-YYYY-MM-DD`) to inspect empirical windows.</div>
      ) : (
        <div className="v3-card">
          <div className="v3-card-head">
            <h2 className="v3-card-title">{p.symbol} — {p.event_type} (Effective: {p.first_tradable_session})</h2>
            <DataStatusPill state={p.sample_sufficient ? 'PASS' : 'WARN'} label={`Cohort n=${p.cohort_size}`} />
          </div>
          <div className="v3-banner warn">
            <strong>Do not draw causal claims from single charts (§9.4):</strong> {p.limitations}
          </div>
          <div className="v3-table-wrap">
            <table className="v3-table">
              <thead>
                <tr><th>Window (Sessions)</th><th>Raw Return</th><th>Nifty 500 Return</th><th>Excess Return</th></tr>
              </thead>
              <tbody>
                {Object.entries(windows).map(([w, vals]) => (
                  <tr key={w}>
                    <td><code>{w}</code></td>
                    <td className="num">{vals.raw_return_pct != null ? `${vals.raw_return_pct}%` : '—'}</td>
                    <td className="num">{vals.benchmark_return_pct != null ? `${vals.benchmark_return_pct}%` : '—'}</td>
                    <td className="num">{vals.excess_return_pct != null ? `${vals.excess_return_pct}%` : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <RunProvenanceBar envelope={envelope} />
    </div>
  );
}
