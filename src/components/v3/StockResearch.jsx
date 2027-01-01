import React, { useEffect, useRef, useState } from 'react';
import { createChart, LineSeries } from 'lightweight-charts';
import { getStockSnapshot } from '../../v3Api.js';
import { CriticalGateBanner, DataStatusPill, EvidenceCard, RunProvenanceBar } from './Primitives.jsx';

const TABS = [
  'Overview', 'Price & Technical', 'Fundamentals', 'Earnings', 'News & Events',
  'Historical Impact', 'Peers & Sector', 'Ownership & Flows', 'AI Research', 'Trade Plan',
];

export default function StockResearch({ symbol, navigate }) {
  const [activeTab, setActiveTab] = useState('Overview');
  const [envelope, setEnvelope] = useState(null);
  const [loading, setLoading] = useState(false);
  const [adjMode, setAdjMode] = useState('adj_close');
  const chartRef = useRef(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    getStockSnapshot(symbol)
      .then((res) => active && setEnvelope(res))
      .catch(() => active && setEnvelope(null))
      .finally(() => active && setLoading(false));
    return () => { active = false; };
  }, [symbol]);

  const data = envelope?.payload || {};
  const candles = data.candles || [];

  useEffect(() => {
    const el = chartRef.current;
    if (!el || candles.length === 0) return undefined;
    el.innerHTML = '';
    const chart = createChart(el, {
      height: 300,
      layout: { background: { color: 'transparent' }, textColor: '#64748b' },
      grid: { vertLines: { color: 'rgba(148,163,184,0.12)' }, horzLines: { color: 'rgba(148,163,184,0.12)' } },
      rightPriceScale: { borderColor: 'rgba(148,163,184,0.25)' },
      timeScale: { borderColor: 'rgba(148,163,184,0.25)' },
    });
    const series = chart.addSeries(LineSeries, { color: '#2563eb', lineWidth: 2, title: adjMode === 'adj_close' ? `${symbol} (Adj)` : `${symbol} (Raw)` });
    series.setData(candles.map((c) => ({ time: c.time, value: adjMode === 'adj_close' ? c.adj_close : c.close })));
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [candles, adjMode, symbol]);

  const f = data.factors || {};

  return (
    <div>
      <div className="v3-card-head">
        <div>
          <h1 style={{ margin: 0, fontSize: '1.25rem' }}>
            {symbol} {data.isin ? <span className="v3-muted num">({data.isin} · {data.series})</span> : ''}
          </h1>
          <div className="v3-muted">Single-company research workspace with factor provenance and dated event timeline.</div>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <span className="num" style={{ fontSize: '1.15rem', fontWeight: 700 }}>
            {data.last_close != null ? `₹${data.last_close}` : 'UNAVAILABLE'}
          </span>
          <DataStatusPill state={envelope?.status} />
        </div>
      </div>

      <CriticalGateBanner dataQuality={envelope?.data_quality} status={envelope?.status} asOf={envelope?.as_of} />

      {loading && <div className="v3-card v3-muted">Loading {symbol} research snapshot...</div>}

      {!loading && !data.found && (
        <div className="v3-card">
          <strong>Symbol `{symbol}` not found in local EOD lake.</strong>
          <p className="v3-muted">Ensure historical bhavcopies covering {symbol} are ingested via <code>uv run stocksage backfill</code>.</p>
        </div>
      )}

      {data.found && (
        <>
          <div className="v3-grid-2">
            <div className="v3-card">
              <div className="v3-card-head">
                <h2 className="v3-card-title">Daily EOD Price Chart ({adjMode === 'adj_close' ? 'Split/Bonus Adjusted' : 'Unadjusted Raw'})</h2>
                <button type="button" className="v3-btn" onClick={() => setAdjMode((m) => (m === 'adj_close' ? 'close' : 'adj_close'))}>
                  Switch to {adjMode === 'adj_close' ? 'Raw Close' : 'Adjusted Close'}
                </button>
              </div>
              <div ref={chartRef} style={{ width: '100%', minHeight: 300 }} />
              <div className="v3-muted" style={{ marginTop: 6 }}>
                Event markers distinguish corporate-action ex-dates from raw price moves. Series semantics are never mixed.
              </div>
            </div>

            <div className="v3-card">
              <h2 className="v3-card-title">Factor &amp; Risk Decomposition</h2>
              <table className="v3-table">
                <tbody>
                  <tr><td>Momentum Rank</td><td className="num"><strong>{f.rank ?? 'UNRANKED'}</strong></td></tr>
                  <tr><td>Composite Z-Score</td><td className="num">{f.score != null ? Number(f.score).toFixed(3) : 'UNAVAILABLE'}</td></tr>
                  <tr><td>6M Return / 12M Return</td><td className="num">{f.r6 != null ? `${(f.r6 * 100).toFixed(2)}%` : '—'} / {f.r12 != null ? `${(f.r12 * 100).toFixed(2)}%` : '—'}</td></tr>
                  <tr><td>252d Annualized Vol</td><td className="num">{f.vol != null ? `${(f.vol * 100).toFixed(2)}%` : '—'}</td></tr>
                  <tr><td>SMA200 / 52w High</td><td className="num">₹{data.sma200 ?? '—'} / ₹{data.high_52w ?? '—'}</td></tr>
                  <tr><td>ATR(14) / 60d Med Value</td><td className="num">₹{data.atr14 ?? '—'} / ₹{data.median_val_cr ?? 0} Cr</td></tr>
                  <tr><td>Universe Filter Status</td><td><code>{data.universe?.reasons || '—'}</code></td></tr>
                  <tr><td>Held Shares (From Fills)</td><td className="num"><strong>{data.held_qty || 0}</strong></td></tr>
                </tbody>
              </table>
            </div>
          </div>

          <div className="v3-card">
            <div className="v3-tabs" role="tablist">
              {TABS.map((t) => (
                <button key={t} type="button" role="tab" aria-selected={activeTab === t} className={`v3-tab ${activeTab === t ? 'active' : ''}`} onClick={() => setActiveTab(t)}>
                  {t}
                </button>
              ))}
            </div>

            {activeTab === 'Overview' && (
              <p className="v3-muted">
                Flags: <code>{f.flags || 'NONE'}</code>. Fundamentals status: <code>{data.fundamentals_status}</code>.
              </p>
            )}
            {activeTab === 'Price & Technical' && (
              <div className="v3-muted num">Latest Close ₹{data.last_close} vs SMA200 ₹{data.sma200 ?? 'UNAVAILABLE'} · 52w High Ratio: {data.high_52w ? `${((data.last_close / data.high_52w) * 100).toFixed(1)}%` : '—'}</div>
            )}
            {(activeTab === 'Fundamentals' || activeTab === 'Earnings' || activeTab === 'Peers & Sector' || activeTab === 'Ownership & Flows') && (
              <div className="v3-banner warn" style={{ marginBottom: 0 }}>
                <strong>UNAVAILABLE — Honest Data Boundary (§2.1 / §11.4):</strong> Point-in-time quarterly filing, consensus estimate, and ownership adapters are disabled until licensed timestamped feeds are connected (never replaced with synthetic guesses).
              </div>
            )}
            {(activeTab === 'News & Events' || activeTab === 'Historical Impact') && (
              <div>
                {(data.events || []).length === 0 ? (
                  <div className="v3-muted">No corporate actions or announcements logged for {symbol}.</div>
                ) : (
                  data.events.map((ev) => (
                    <EvidenceCard
                      key={ev.event_id}
                      title={`${symbol} ${ev.type} (ratio=${ev.ratio}, amt=₹${ev.amount})`}
                      why="Exchange corporate action event stored in DuckDB lake."
                      source={ev.source}
                      timestamp={ev.date}
                      onOpen={() => navigate(`/events/${ev.event_id}`)}
                    />
                  ))
                )}
              </div>
            )}
            {activeTab === 'AI Research' && (
              <div className="v3-muted">
                <strong>9-Section Evidence Brief Contract (§14.3):</strong> LLMs are restricted to structured fact extraction with source spans &amp; invalidation criteria; no autonomous trade verdict allowed. Save structured notes in the Research Library.
              </div>
            )}
            {activeTab === 'Trade Plan' && (
              <div>
                <p><strong>Human-in-the-loop Conditional Plan:</strong></p>
                <ul>
                  <li>Entry Rule: Eligible ONLY if <code>BUY_CANDIDATE</code> flag active and Data Gate = <code>PASS</code>.</li>
                  <li>Exit Invalidation: Close &lt; SMA200 (₹{data.sma200 ?? 'UNAVAILABLE'}) or momentum rank &gt; 40.</li>
                  <li>Catastrophic ATR Reference (candidate): Close − 4×ATR14 = {data.atr14 ? `₹${(data.last_close - 4 * data.atr14).toFixed(2)}` : 'UNAVAILABLE'}.</li>
                </ul>
              </div>
            )}
          </div>
        </>
      )}

      <RunProvenanceBar envelope={envelope} />
    </div>
  );
}
