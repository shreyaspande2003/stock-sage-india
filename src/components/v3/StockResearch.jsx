import React, { useEffect, useRef, useState } from 'react';
import { createChart, LineSeries } from 'lightweight-charts';
import { getStockSnapshot } from '../../v3Api.js';
import { CriticalGateBanner, DataStatusPill, EvidenceCard, RunProvenanceBar } from './Primitives.jsx';

export default function StockResearch({ symbol, navigate, showAdvanced = false }) {
  const [activeTab, setActiveTab] = useState('Trade Plan');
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
  const f = data.factors || {};
  const live = data.live_analysis || null;

  useEffect(() => {
    const el = chartRef.current;
    if (!el || candles.length === 0) return undefined;
    el.innerHTML = '';
    const chart = createChart(el, {
      height: 310,
      layout: { background: { color: 'transparent' }, textColor: '#64748b' },
      grid: { vertLines: { color: 'rgba(148,163,184,0.12)' }, horzLines: { color: 'rgba(148,163,184,0.12)' } },
      rightPriceScale: { borderColor: 'rgba(148,163,184,0.25)' },
      timeScale: { borderColor: 'rgba(148,163,184,0.25)' },
    });
    const series = chart.addSeries(LineSeries, {
      color: '#2563eb',
      lineWidth: 2,
      title: adjMode === 'adj_close' ? `${symbol} (Adj)` : `${symbol} (Raw)`,
    });
    series.setData(candles.map((c) => ({ time: c.time, value: adjMode === 'adj_close' ? (c.adj_close ?? c.close) : c.close })));
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [candles, adjMode, symbol]);

  const tabs = showAdvanced
    ? ['Trade Plan', 'Technical Indicators', 'Latest News', 'Quant Factors']
    : ['Trade Plan', 'Technical Indicators', 'Latest News'];

  return (
    <div>
      <div className="v3-card-head">
        <div>
          <h1 style={{ margin: 0, fontSize: '1.3rem' }}>
            {symbol} {data.name ? <span className="v3-muted">— {data.name}</span> : ''}
          </h1>
          <div className="v3-muted">
            {data.series || 'NSE'} {data.market_cap_cr ? `· Market Cap: ₹${Number(data.market_cap_cr).toLocaleString('en-IN')} Cr` : ''} {data.pe ? `· P/E: ${data.pe}` : ''}
          </div>
        </div>
        <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
          <span className="num" style={{ fontSize: '1.25rem', fontWeight: 700 }}>
            {data.last_close != null ? `₹${data.last_close}` : 'UNAVAILABLE'}
          </span>
          {data.change_pct != null && (
            <DataStatusPill
              state={data.change_pct >= 0 ? 'PASS' : 'FAILED'}
              label={`${data.change_pct >= 0 ? '+' : ''}${data.change_pct}%`}
            />
          )}
          <DataStatusPill state={envelope?.status} />
        </div>
      </div>

      {envelope && (envelope.status === 'UNAVAILABLE' || envelope?.data_quality?.state === 'NO_TRADE') && (
        <CriticalGateBanner dataQuality={envelope?.data_quality} status={envelope?.status} asOf={envelope?.as_of} />
      )}

      {loading && <div className="v3-card v3-muted">Loading live quote, chart, and technical setup for {symbol}...</div>}

      {!loading && !data.found && (
        <div className="v3-card">
          <strong>Symbol `{symbol}` not found.</strong>
          <p className="v3-muted">Check the NSE ticker symbol in the search box (for example RELIANCE, TCS, CUPID, HDFCBANK).</p>
        </div>
      )}

      {data.found && (
        <>
          <div className="v3-grid-2">
            <div className="v3-card">
              <div className="v3-card-head">
                <h2 className="v3-card-title">Daily Price Chart ({candles.length} sessions)</h2>
                {showAdvanced && (
                  <button type="button" className="v3-btn" onClick={() => setAdjMode((m) => (m === 'adj_close' ? 'close' : 'adj_close'))}>
                    {adjMode === 'adj_close' ? 'Raw Close' : 'Adjusted Close'}
                  </button>
                )}
              </div>
              <div ref={chartRef} style={{ width: '100%', minHeight: 310 }} />
            </div>

            <div className="v3-card">
              <div className="v3-card-head">
                <h2 className="v3-card-title">Key Setup &amp; Levels</h2>
                {live && (
                  <DataStatusPill
                    state={live.bias === 'BULLISH' ? 'PASS' : live.bias === 'BEARISH' ? 'FAILED' : 'EOD'}
                    label={`${live.setup} (${live.quality_score ?? '—'}/100)`}
                  />
                )}
              </div>
              <table className="v3-table">
                <tbody>
                  {live ? (
                    <>
                      <tr><td>Verdict / Bias</td><td><strong>{live.verdict || live.bias}</strong></td></tr>
                      <tr><td>Suggested Entry</td><td className="num"><strong>{live.entry ? `₹${live.entry}` : '—'}</strong></td></tr>
                      <tr><td>Stop Loss</td><td className="num" style={{ color: 'var(--status-red)', fontWeight: 600 }}>{live.stop ? `₹${live.stop}` : '—'}</td></tr>
                      <tr><td>Target 1 / Target 2</td><td className="num" style={{ color: 'var(--status-green)', fontWeight: 600 }}>{live.t1 ? `₹${live.t1}` : '—'} / {live.t2 ? `₹${live.t2}` : '—'}</td></tr>
                      <tr><td>Risk : Reward (T1)</td><td className="num">{live.risk_reward ? `1 : ${live.risk_reward}` : '—'}</td></tr>
                      <tr><td>52W Range</td><td className="num">₹{data.low_52w ?? '—'} – ₹{data.high_52w ?? '—'}</td></tr>
                      <tr><td>6M / 12M Performance</td><td className="num">{f.r6 != null ? `${(f.r6 * 100).toFixed(1)}%` : '—'} / {f.r12 != null ? `${(f.r12 * 100).toFixed(1)}%` : '—'}</td></tr>
                    </>
                  ) : (
                    <>
                      <tr><td>Momentum Rank</td><td className="num"><strong>{f.rank ?? 'UNRANKED'}</strong></td></tr>
                      <tr><td>Composite Score</td><td className="num">{f.score != null ? Number(f.score).toFixed(2) : 'UNAVAILABLE'}</td></tr>
                      <tr><td>6M / 12M Return</td><td className="num">{f.r6 != null ? `${(f.r6 * 100).toFixed(1)}%` : '—'} / {f.r12 != null ? `${(f.r12 * 100).toFixed(1)}%` : '—'}</td></tr>
                      <tr><td>SMA 200 / 52W High</td><td className="num">₹{data.sma200 ?? '—'} / ₹{data.high_52w ?? '—'}</td></tr>
                      <tr><td>ATR (14)</td><td className="num">₹{data.atr14 ?? '—'}</td></tr>
                      <tr><td>Held Shares</td><td className="num"><strong>{data.held_qty || 0}</strong></td></tr>
                    </>
                  )}
                </tbody>
              </table>
            </div>
          </div>

          <div className="v3-card">
            <div className="v3-tabs" role="tablist">
              {tabs.map((t) => (
                <button key={t} type="button" role="tab" aria-selected={activeTab === t} className={`v3-tab ${activeTab === t ? 'active' : ''}`} onClick={() => setActiveTab(t)}>
                  {t}
                </button>
              ))}
            </div>

            {activeTab === 'Trade Plan' && (
              <div>
                {live?.how_to_trade && <p style={{ marginTop: 0 }}><strong>Summary:</strong> {live.how_to_trade}</p>}
                {(live?.why || []).length > 0 && (
                  <ul style={{ margin: '0 0 8px 18px', fontSize: '0.88rem', color: 'var(--text-secondary)' }}>
                    {live.why.map((w, i) => <li key={i}>{w}</li>)}
                  </ul>
                )}
                {!live && (
                  <div className="v3-muted">
                    Candidate flags: <code>{f.flags || 'NONE'}</code> · Exit if price closes below SMA 200 (₹{data.sma200 ?? '—'}).
                  </div>
                )}
              </div>
            )}

            {activeTab === 'Technical Indicators' && (
              <div className="v3-grid-4" style={{ marginBottom: 0 }}>
                <div><div className="v3-muted">RSI (14)</div><div className="num" style={{ fontWeight: 700 }}>{live?.rsi ?? '—'}</div></div>
                <div><div className="v3-muted">EMA 20 / EMA 50</div><div className="num" style={{ fontWeight: 700 }}>₹{live?.ema20 ?? '—'} / ₹{live?.ema50 ?? '—'}</div></div>
                <div><div className="v3-muted">200 DMA</div><div className="num" style={{ fontWeight: 700 }}>₹{data.sma200 ?? '—'}</div></div>
                <div><div className="v3-muted">RS Rating / ADX</div><div className="num" style={{ fontWeight: 700 }}>{live?.rs_rating ?? '—'} / {live?.adx ?? '—'}</div></div>
              </div>
            )}

            {activeTab === 'Latest News' && (
              <div>
                {(data.events || []).length === 0 ? (
                  <div className="v3-muted">No recent news or corporate events found for {symbol}.</div>
                ) : (
                  data.events.map((ev) => (
                    <EvidenceCard
                      key={ev.event_id}
                      title={ev.title || `${symbol} ${ev.type} (ratio=${ev.ratio}, amt=₹${ev.amount})`}
                      why={ev.type === 'NEWS' ? `Recent headline for ${symbol}` : 'Exchange corporate action event.'}
                      source={ev.source}
                      timestamp={ev.date}
                      onOpen={showAdvanced && !String(ev.event_id).startsWith('NEWS-') ? () => navigate(`/events/${ev.event_id}`) : undefined}
                    />
                  ))
                )}
              </div>
            )}

            {activeTab === 'Quant Factors' && (
              <div className="v3-muted num">
                Composite Score: {f.score ?? '—'} · 252d Ann Vol: {f.vol != null ? `${(f.vol * 100).toFixed(2)}%` : '—'} · Med Daily Value: ₹{data.median_val_cr ?? 0} Cr · Filter: {data.universe?.reasons || '—'}
              </div>
            )}
          </div>
        </>
      )}

      {showAdvanced && <RunProvenanceBar envelope={envelope} />}
    </div>
  );
}
