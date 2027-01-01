import React, { useEffect, useRef, useState } from 'react';
import { createChart, LineSeries } from 'lightweight-charts';
import { getStockSnapshot, runDeepStockAnalysis } from '../../v3Api.js';
import { CriticalGateBanner, DataStatusPill, EvidenceCard, RunProvenanceBar } from './Primitives.jsx';

function verdictBadgeState(verdict) {
  const v = String(verdict || '').toUpperCase();
  if (v.includes('BUY') || v.includes('STRONG')) return 'PASS';
  if (v.includes('SELL') || v.includes('EXIT') || v.includes('AVOID')) return 'FAILED';
  return 'DELAYED';
}

export default function StockResearch({ symbol, navigate, showAdvanced = false }) {
  const [activeTab, setActiveTab] = useState('What\'s Right & Wrong');
  const [envelope, setEnvelope] = useState(null);
  const [loading, setLoading] = useState(false);
  const [deepLoading, setDeepLoading] = useState(false);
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

  const handleDeepAnalyze = async () => {
    setDeepLoading(true);
    try {
      const res = await runDeepStockAnalysis(symbol);
      setEnvelope(res);
    } catch {
      // Keep existing deterministic analysis on failure
    } finally {
      setDeepLoading(false);
    }
  };

  const data = envelope?.payload || {};
  const candles = data.candles || [];
  const f = data.factors || {};
  const adv = data.live_analysis || null;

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
    const series = chart.addSeries(LineSeries, {
      color: '#2563eb',
      lineWidth: 2,
      title: adjMode === 'adj_close' ? `${symbol}` : `${symbol} (Raw)`,
    });
    series.setData(candles.map((c) => ({ time: c.time, value: adjMode === 'adj_close' ? (c.adj_close ?? c.close) : c.close })));

    // Overlay Entry, Stop Loss & Target 1 right onto the chart for visual confirmation
    if (adv?.entry) {
      series.createPriceLine({ price: Number(adv.entry), color: '#2563eb', lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: 'Entry' });
    }
    if (adv?.stop) {
      series.createPriceLine({ price: Number(adv.stop), color: '#dc2626', lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: 'Stop Loss' });
    }
    if (adv?.t1) {
      series.createPriceLine({ price: Number(adv.t1), color: '#16a34a', lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: 'Target 1' });
    }

    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [candles, adjMode, symbol, adv?.entry, adv?.stop, adv?.t1]);

  const tabs = showAdvanced
    ? ["What's Right & Wrong", 'Execution Plan', '5-Pillar Scores', 'News & Events', 'Quant Factors']
    : ["What's Right & Wrong", 'Execution Plan', '5-Pillar Scores', 'News & Events'];

  return (
    <div>
      {/* Header with Live Price + Deep AI Button */}
      <div className="v3-card-head">
        <div>
          <h1 style={{ margin: 0, fontSize: '1.3rem' }}>
            {symbol} {data.name ? <span className="v3-muted">— {data.name}</span> : ''}
          </h1>
          <div className="v3-muted">
            {data.series || 'NSE'} {data.market_cap_cr ? `· MCap ₹${Number(data.market_cap_cr).toLocaleString('en-IN')} Cr` : ''} {data.pe ? `· P/E ${data.pe}` : ''}
          </div>
        </div>
        <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
          <span className="num" style={{ fontSize: '1.25rem', fontWeight: 700 }}>
            {data.last_close != null ? `₹${data.last_close}` : 'UNAVAILABLE'}
          </span>
          {data.change_pct != null && (
            <DataStatusPill
              state={data.change_pct >= 0 ? 'PASS' : 'FAILED'}
              label={`${data.change_pct >= 0 ? '+' : ''}${data.change_pct}%`}
            />
          )}
          {adv?.ai_available && (
            <button type="button" className="v3-btn primary" onClick={handleDeepAnalyze} disabled={deepLoading || loading}>
              {deepLoading ? 'Running Multi-Agent AI...' : 'Run Deep AI Debate'}
            </button>
          )}
        </div>
      </div>

      {envelope && (envelope.status === 'UNAVAILABLE' || envelope?.data_quality?.state === 'NO_TRADE') && (
        <CriticalGateBanner dataQuality={envelope?.data_quality} status={envelope?.status} asOf={envelope?.as_of} />
      )}

      {loading && <div className="v3-card v3-muted">Analyzing {symbol} (trend, volume, global cues, Bull vs Bear verdict)...</div>}

      {!loading && !data.found && (
        <div className="v3-card">
          <strong>Symbol `{symbol}` not found.</strong>
          <p className="v3-muted">Try searching any NSE symbol in the bar above (e.g. RELIANCE, CUPID, TCS, HDFCBANK).</p>
        </div>
      )}

      {data.found && (
        <>
          {/* TOP VERDICT CARD: Explicit BUY / WAIT / SELL + Exact Entry, Exit, Target + Why */}
          {adv && (
            <div className="v3-card" style={{ borderLeft: '4px solid var(--accent-blue)' }}>
              <div className="v3-card-head">
                <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
                  <DataStatusPill state={verdictBadgeBadge(adv.verdict)} label={`VERDICT: ${adv.verdict}`} />
                  <strong className="num">Confidence: {adv.confidence}/10</strong>
                  <span className="v3-pill neutral">Setup: {adv.setup}</span>
                  <span className="v3-pill neutral">Score: {adv.quality_score}/100</span>
                </div>
                <span className="v3-muted" style={{ fontSize: '0.76rem' }}>{adv.engine_label}</span>
              </div>

              <p style={{ margin: '0 0 12px 0', fontSize: '0.92rem', fontWeight: 500 }}>
                {adv.action_summary}
              </p>

              {/* Held-stock personalized advisory if user owns this stock */}
              {adv.holding_advice && (
                <div className="v3-banner warn" style={{ marginBottom: 12 }}>
                  <strong>YOU HOLD {data.held_qty} SHARES: {adv.holding_advice.action}</strong> — {adv.holding_advice.reason}
                </div>
              )}

              <div className="v3-grid-4" style={{ marginBottom: 0 }}>
                <div>
                  <div className="v3-kpi-lbl">
                    {String(adv.verdict || '').includes('BUY')
                      ? 'Buy Zone / Entry'
                      : String(adv.verdict || '').includes('AVOID')
                        ? 'Current Price (Avoid New Buy)'
                        : 'Current Price / Watch Level'}
                  </div>
                  <div className="num" style={{ fontSize: '1.15rem', fontWeight: 700 }}>
                    {adv.entry ? `₹${adv.entry}` : '—'}
                  </div>
                </div>
                <div>
                  <div className="v3-kpi-lbl">Hard Stop Loss (Exit)</div>
                  <div className="num" style={{ fontSize: '1.15rem', fontWeight: 700, color: 'var(--status-red)' }}>
                    {adv.stop ? `₹${adv.stop}` : '—'}
                  </div>
                </div>
                <div>
                  <div className="v3-kpi-lbl">Target 1 (Book 50%) / T2</div>
                  <div className="num" style={{ fontSize: '1.15rem', fontWeight: 700, color: 'var(--status-green)' }}>
                    ₹{adv.t1 ?? '—'} / ₹{adv.t2 ?? '—'}
                  </div>
                </div>
                <div>
                  <div className="v3-kpi-lbl">Risk : Reward &amp; Size</div>
                  <div className="num" style={{ fontSize: '1.05rem', fontWeight: 700 }}>
                    {adv.risk_reward} · {adv.position_size}
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* WHAT'S RIGHT vs WHAT'S WRONG (Bull Case vs Bear Case) */}
          {adv && (
            <div className="v3-grid-2">
              <div className="v3-card" style={{ borderTop: '3px solid var(--status-green)' }}>
                <div className="v3-card-head">
                  <h2 className="v3-card-title" style={{ color: 'var(--status-green)' }}>✓ What Is Right (Bull Case)</h2>
                  <DataStatusPill state="PASS" label={adv.debate_winner || 'Pros'} />
                </div>
                {adv.bull_thesis && <p style={{ marginTop: 0, fontSize: '0.86rem' }}>{adv.bull_thesis}</p>}
                <ul style={{ margin: 0, paddingLeft: 18, fontSize: '0.84rem', color: 'var(--text-secondary)' }}>
                  {(adv.whats_right || []).map((item, i) => <li key={i} style={{ marginBottom: 4 }}>{item}</li>)}
                </ul>
              </div>

              <div className="v3-card" style={{ borderTop: '3px solid var(--status-red)' }}>
                <div className="v3-card-head">
                  <h2 className="v3-card-title" style={{ color: 'var(--status-red)' }}>✕ What Is Wrong (Bear Case &amp; Risks)</h2>
                  <DataStatusPill state="FAILED" label="Risks" />
                </div>
                {adv.bear_thesis && <p style={{ marginTop: 0, fontSize: '0.86rem' }}>{adv.bear_thesis}</p>}
                <ul style={{ margin: 0, paddingLeft: 18, fontSize: '0.84rem', color: 'var(--text-secondary)' }}>
                  {(adv.whats_wrong || []).map((item, i) => <li key={i} style={{ marginBottom: 4 }}>{item}</li>)}
                </ul>
              </div>
            </div>
          )}

          {/* Supporting Chart with Entry/Stop/Target Lines + Key Indicators */}
          <div className="v3-grid-2">
            <div className="v3-card">
              <div className="v3-card-head">
                <h2 className="v3-card-title">Price Chart with Entry / Stop / Target Lines</h2>
                {showAdvanced && (
                  <button type="button" className="v3-btn" onClick={() => setAdjMode((m) => (m === 'adj_close' ? 'close' : 'adj_close'))}>
                    {adjMode === 'adj_close' ? 'Raw Close' : 'Adjusted Close'}
                  </button>
                )}
              </div>
              <div ref={chartRef} style={{ width: '100%', minHeight: 300 }} />
            </div>

            <div className="v3-card">
              <h2 className="v3-card-title" style={{ marginBottom: 10 }}>Technicals, Smart Money &amp; Horizon</h2>
              <table className="v3-table">
                <tbody>
                  <tr><td>RSI (14) / ADX</td><td className="num">{adv?.rsi ?? '—'} / {adv?.adx ?? '—'}</td></tr>
                  <tr><td>EMA 20 / EMA 50 / 200 DMA</td><td className="num">₹{adv?.ema20 ?? '—'} / ₹{adv?.ema50 ?? '—'} / ₹{data.sma200 ?? '—'}</td></tr>
                  <tr><td>52-Week Low – High</td><td className="num">₹{data.low_52w ?? '—'} – ₹{data.high_52w ?? '—'}</td></tr>
                  <tr><td>RS Rating vs NIFTY</td><td className="num">{adv?.rs_rating ?? '—'} / 99</td></tr>
                  <tr><td>Institutional Footprint</td><td><strong>{adv?.smart_money?.badge || '—'}</strong></td></tr>
                  <tr><td>6M / 12M Return</td><td className="num">{f.r6 != null ? `${(f.r6 * 100).toFixed(1)}%` : '—'} / {f.r12 != null ? `${(f.r12 * 100).toFixed(1)}%` : '—'}</td></tr>
                  <tr><td>Mid / Long Term Call</td><td><strong>{adv?.mid_term?.action || '—'}</strong> / <strong>{adv?.long_term?.action || '—'}</strong></td></tr>
                </tbody>
              </table>
            </div>
          </div>

          {/* Detail Tabs */}
          <div className="v3-card">
            <div className="v3-tabs" role="tablist">
              {tabs.map((t) => (
                <button key={t} type="button" role="tab" aria-selected={activeTab === t} className={`v3-tab ${activeTab === t ? 'active' : ''}`} onClick={() => setActiveTab(t)}>
                  {t}
                </button>
              ))}
            </div>

            {activeTab === "What's Right & Wrong" && (
              <div style={{ fontSize: '0.86rem' }}>
                <p style={{ marginTop: 0 }}><strong>Debate Outcome:</strong> {adv?.debate_reason || adv?.how_to_trade || 'No active debate summary.'}</p>
                {adv?.smart_money?.note && <p className="v3-muted">{adv.smart_money.note}</p>}
              </div>
            )}

            {activeTab === 'Execution Plan' && (
              <div>
                {adv?.roadmap ? (
                  <div className="v3-grid-4" style={{ marginBottom: 0 }}>
                    {Object.values(adv.roadmap).map((ph) => (
                      <div key={ph.step} style={{ border: '1px solid var(--border)', borderRadius: 6, padding: 10 }}>
                        <strong style={{ fontSize: '0.84rem' }}>{ph.title}</strong>
                        <div className="num" style={{ margin: '4px 0', fontWeight: 700 }}>{ph.price || `Trail ₹${ph.trail10}`}</div>
                        <div className="v3-muted" style={{ fontSize: '0.78rem' }}>{ph.rule}</div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="v3-muted">Exit if daily close drops below stop loss or 200 DMA.</div>
                )}
              </div>
            )}

            {activeTab === '5-Pillar Scores' && (
              <div className="v3-table-wrap">
                <table className="v3-table">
                  <thead>
                    <tr><th>Pillar</th><th>Score</th><th>Status</th><th>Finding</th></tr>
                  </thead>
                  <tbody>
                    {(adv?.pillars || []).map((p) => (
                      <tr key={p.id}>
                        <td><strong>{p.name}</strong></td>
                        <td className="num">{p.score} / {p.maxScore}</td>
                        <td><DataStatusPill state={p.score >= p.maxScore * 0.65 ? 'PASS' : p.score >= p.maxScore * 0.45 ? 'DELAYED' : 'FAILED'} label={p.statusBadge} /></td>
                        <td style={{ fontSize: '0.82rem' }}>{p.summary}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {activeTab === 'News & Events' && (
              <div>
                {(data.events || []).length === 0 ? (
                  <div className="v3-muted">No recent news or corporate events found for {symbol}.</div>
                ) : (
                  data.events.map((ev) => (
                    <EvidenceCard
                      key={ev.event_id}
                      title={ev.title || `${symbol} ${ev.type} (ratio=${ev.ratio}, amt=₹${ev.amount})`}
                      why={ev.type === 'NEWS' ? `Headline affecting ${symbol}` : 'Exchange corporate action event.'}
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
                Score: {f.score ?? '—'} · 252d Ann Vol: {f.vol != null ? `${(f.vol * 100).toFixed(2)}%` : '—'} · Med Daily Value: ₹{data.median_val_cr ?? 0} Cr · Filter: {data.universe?.reasons || '—'}
              </div>
            )}
          </div>
        </>
      )}

      {showAdvanced && <RunProvenanceBar envelope={envelope} />}
    </div>
  );
}

function verdictBadgeBadge(verdict) {
  return verdictBadgeState(verdict);
}
