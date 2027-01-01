import React from 'react';

export function DataStatusPill({ state, label }) {
  const norm = String(state || 'UNAVAILABLE').toUpperCase();
  const map = {
    PASS: { cls: 'pass', icon: '✓', text: 'PASS' },
    EOD: { cls: 'info', icon: '●', text: 'EOD' },
    LIVE: { cls: 'pass', icon: '●', text: 'LIVE' },
    ON: { cls: 'pass', icon: '▲', text: 'TREND ON' },
    DELAYED: { cls: 'warn', icon: '◐', text: 'DELAYED' },
    STALE: { cls: 'warn', icon: '!', text: 'STALE' },
    EXITS_ONLY: { cls: 'warn', icon: '!', text: 'EXITS ONLY' },
    OFF: { cls: 'fail', icon: '▼', text: 'TREND OFF' },
    NO_TRADE: { cls: 'fail', icon: '✕', text: 'NO TRADE' },
    FAILED: { cls: 'fail', icon: '✕', text: 'FAILED' },
    UNAVAILABLE: { cls: 'neutral', icon: '—', text: 'UNAVAILABLE' },
    UNKNOWN: { cls: 'neutral', icon: '?', text: 'UNKNOWN' },
  };
  const cfg = map[norm] || map.UNAVAILABLE;
  return (
    <span className={`v3-pill ${cfg.cls}`} title={label || cfg.text}>
      <span aria-hidden="true">{cfg.icon}</span>
      <span>{label || cfg.text}</span>
    </span>
  );
}

export function KpiTile({ label, value, sub, status, onClick }) {
  return (
    <div
      className={`v3-kpi ${onClick ? 'clickable' : ''}`}
      onClick={onClick}
      role={onClick ? 'button' : undefined}
      tabIndex={onClick ? 0 : undefined}
      onKeyDown={onClick ? (e) => e.key === 'Enter' && onClick() : undefined}
    >
      <div className="v3-kpi-lbl">{label}</div>
      <div className="v3-kpi-val num">{value ?? 'UNAVAILABLE'}</div>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
        <span className="v3-kpi-sub">{sub}</span>
        {status && <DataStatusPill state={status} />}
      </div>
    </div>
  );
}

export function CriticalGateBanner({ dataQuality, status, asOf }) {
  const qState = dataQuality?.state || 'NO_TRADE';
  if (qState === 'PASS' && status === 'EOD') return null;

  const failedChecks = (dataQuality?.checks || []).filter((c) => !c.passed);
  const isHardBlock = qState === 'NO_TRADE' || status === 'UNAVAILABLE';
  return (
    <div className={`v3-banner ${isHardBlock ? 'critical' : 'warn'}`} role="alert">
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <strong>
          {isHardBlock ? '✕ NO TRADE GATE ACTIVE' : '! EXITS ONLY / STALE DATA WARNING'}
          {asOf ? ` — Latest Bar: ${asOf.slice(0, 10)}` : ' — Dataset Unavailable'}
        </strong>
        <DataStatusPill state={qState} />
      </div>
      {failedChecks.length > 0 && (
        <ul style={{ margin: '6px 0 0 18px', fontSize: '0.82rem' }}>
          {failedChecks.map((c) => (
            <li key={c.name}>
              <code>{c.name}</code>: {c.message}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function EvidenceCard({ title, why, source, timestamp, confidence, tags = [], onOpen }) {
  return (
    <div className="v3-card" style={{ marginBottom: 10 }}>
      <div className="v3-card-head" style={{ marginBottom: 4 }}>
        <strong style={{ fontSize: '0.9rem' }}>{title}</strong>
        {confidence && <DataStatusPill state={confidence.includes('HIGH') ? 'PASS' : 'INFO'} label={confidence} />}
      </div>
      <p style={{ margin: '0 0 6px 0', fontSize: '0.84rem', color: 'var(--text-secondary)' }}>{why}</p>
      <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, fontSize: '0.76rem', color: 'var(--text-muted)' }}>
        <span>Source: <code>{source || 'N/A'}</code> · Effective: <code>{timestamp || 'N/A'}</code></span>
        <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
          {tags.map((t) => <span key={t} className="v3-pill neutral">{t}</span>)}
          {onOpen && (
            <button type="button" className="v3-btn" onClick={onOpen}>
              Inspect Study →
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

export function RunProvenanceBar({ envelope }) {
  if (!envelope) return null;
  const prov = envelope.provenance || {};
  return (
    <footer className="v3-provenance-footer" aria-label="Run provenance">
      <span>As-of: <code className="num">{envelope.as_of || 'UNAVAILABLE'}</code></span>
      <span>Feed: <DataStatusPill state={envelope.status} /></span>
      <span>Run: <code>{prov.run_id || '—'}</code></span>
      <span>Commit: <code>{prov.code_commit || '—'}</code></span>
      <span>Config: <code>{String(prov.config_hash || '').slice(0, 12)}</code></span>
      <span>Data: <code>{String(prov.data_hash || '').slice(0, 12)}</code></span>
    </footer>
  );
}
