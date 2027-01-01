import React, { useEffect, useState } from 'react';
import { getDiscover } from '../../v3Api.js';
import { CriticalGateBanner, DataStatusPill, RunProvenanceBar } from './Primitives.jsx';

export default function StockDiscovery({ navigate, onInspectStock, showAdvanced = false }) {
  const [search, setSearch] = useState('');
  const [eligibleOnly, setEligibleOnly] = useState(true);
  const [flagFilter, setFlagFilter] = useState('');
  const [sortBy, setSortBy] = useState('rank');
  const [sortDir, setSortDir] = useState('asc');
  const [page, setPage] = useState(1);
  const [envelope, setEnvelope] = useState(null);
  const [compareList, setCompareList] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = async (overridePage = page) => {
    setError('');
    setLoading(true);
    try {
      const res = await getDiscover({
        search,
        eligible_only: eligibleOnly,
        flag: flagFilter,
        sort_by: sortBy,
        sort_dir: sortDir,
        page: overridePage,
        page_size: 40,
      });
      setEnvelope(res);
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load(page);
  }, [eligibleOnly, flagFilter, sortBy, sortDir, page]);

  const toggleSort = (col) => {
    if (sortBy === col) setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'));
    else {
      setSortBy(col);
      setSortDir(col === 'rank' || col === 'symbol' ? 'asc' : 'desc');
    }
  };

  const toggleCompare = (row) => {
    setCompareList((prev) => {
      if (prev.some((x) => x.symbol === row.symbol)) return prev.filter((x) => x.symbol !== row.symbol);
      return prev.length >= 2 ? [prev[1], row] : [...prev, row];
    });
  };

  const items = envelope?.payload?.items || [];
  const total = envelope?.payload?.total || 0;
  const exportUrl = `/api/v3/discover.csv?search=${encodeURIComponent(search)}&eligible_only=${eligibleOnly}&flag=${encodeURIComponent(flagFilter)}&sort_by=${sortBy}&sort_dir=${sortDir}`;

  return (
    <div>
      <div className="v3-card-head">
        <div>
          <h1 style={{ margin: 0, fontSize: '1.3rem' }}>Top Picks &amp; Stock Screener</h1>
          <div className="v3-muted">Live NSE stock rankings by momentum, technical setup quality, and risk/reward levels.</div>
        </div>
        <a className="v3-btn" href={exportUrl} download="stocksage_discover.csv">Download CSV</a>
      </div>

      {envelope && (envelope.status === 'UNAVAILABLE' || envelope?.data_quality?.state === 'NO_TRADE') && (
        <CriticalGateBanner dataQuality={envelope?.data_quality} status={envelope?.status} asOf={envelope?.as_of} />
      )}
      {error && <div className="v3-banner critical">{error}</div>}

      {/* Saved Views & Filter Controls */}
      <div className="v3-card" style={{ display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center' }}>
        <input
          type="text"
          className="v3-search-input"
          placeholder="Filter ticker..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && load(1)}
        />
        <select value={flagFilter} onChange={(e) => { setFlagFilter(e.target.value); setPage(1); }} className="v3-btn">
          <option value="">Saved View: All Ranked</option>
          <option value="BUY_CANDIDATE">Core Buy Candidates (≤20)</option>
          <option value="HOLD_ELIGIBLE">Hold Buffer Zone (≤40)</option>
          <option value="ABOVE_SMA200">Above SMA200 Only</option>
        </select>
        <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: '0.84rem' }}>
          <input type="checkbox" checked={eligibleOnly} onChange={(e) => { setEligibleOnly(e.target.checked); setPage(1); }} />
          Active Screened Pool Only
        </label>
        <button type="button" className="v3-btn primary" onClick={() => { setPage(1); load(1); }}>Apply Filter</button>
      </div>

      {/* Side-by-Side Comparison Strip */}
      {compareList.length > 0 && (
        <div className="v3-card">
          <div className="v3-card-head">
            <h2 className="v3-card-title">Side-by-Side Comparison ({compareList.length}/2)</h2>
            <button type="button" className="v3-btn" onClick={() => setCompareList([])}>Clear</button>
          </div>
          <div className="v3-grid-2" style={{ marginBottom: 0 }}>
            {compareList.map((c) => (
              <div key={c.symbol} style={{ border: '1px solid var(--border)', borderRadius: 6, padding: 10 }}>
                <div className="v3-card-head">
                  <strong>{c.symbol} (Rank #{c.rank ?? '—'})</strong>
                  <button type="button" className="v3-btn" onClick={() => navigate(`/stocks/${c.symbol}`)}>Workspace →</button>
                </div>
                <div className="num" style={{ fontSize: '0.82rem' }}>
                  Close: ₹{c.close ?? '—'} · 6M: {c.r6_pct ?? '—'}% · 12M: {c.r12_pct ?? '—'}% · Vol: {c.vol_pct ?? '—'}% · Score: {c.score ?? '—'} · MedVal: ₹{c.median_val_cr} Cr
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Server-Paginated Table */}
      <div className="v3-card">
        <div className="v3-table-wrap">
          <table className="v3-table">
            <thead>
              <tr>
                <th>Cmp</th>
                <th onClick={() => toggleSort('rank')} style={{ cursor: 'pointer' }}>Rank</th>
                <th onClick={() => toggleSort('symbol')} style={{ cursor: 'pointer' }}>Symbol</th>
                <th onClick={() => toggleSort('close')} style={{ cursor: 'pointer' }}>Price</th>
                <th onClick={() => toggleSort('score')} style={{ cursor: 'pointer' }}>Score</th>
                <th>Verdict / Setup</th>
                <th>Entry / Stop / Target 1</th>
                <th>What&apos;s Right / Notes</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {loading && items.length === 0 ? (
                <tr><td colSpan={9} className="v3-muted">Scanning live NSE stocks...</td></tr>
              ) : items.length === 0 ? (
                <tr><td colSpan={9} className="v3-muted">No matching stocks found for current filter.</td></tr>
              ) : (
                items.map((r) => (
                  <tr key={r.symbol}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`Compare ${r.symbol}`}
                        checked={compareList.some((x) => x.symbol === r.symbol)}
                        onChange={() => toggleCompare(r)}
                      />
                    </td>
                    <td className="num">{r.rank ?? '—'}</td>
                    <td>
                      <button type="button" className="v3-btn" onClick={() => onInspectStock(r)}>
                        <strong>{r.symbol}</strong>
                      </button>
                    </td>
                    <td className="num">{r.close != null ? `₹${r.close}` : 'UNAVAILABLE'}</td>
                    <td className="num"><strong>{r.score ?? '—'}</strong></td>
                    <td>
                      <DataStatusPill
                        state={r.trade_worthy ? 'PASS' : r.verdict === 'AVOID' ? 'FAILED' : 'EOD'}
                        label={r.verdict || r.setup || r.flags}
                      />
                    </td>
                    <td className="num" style={{ fontSize: '0.78rem' }}>
                      {String(r.verdict || '').includes('BUY') ? 'Buy' : 'Ref'} ₹{r.entry ?? r.close ?? '—'} · SL ₹{r.stop ?? '—'} · T1 ₹{r.t1 ?? '—'}
                    </td>
                    <td style={{ fontSize: '0.78rem', color: 'var(--text-secondary)' }}>{r.whats_right || r.reasons}</td>
                    <td>
                      <button type="button" className="v3-btn primary" onClick={() => navigate(`/stocks/${encodeURIComponent(r.symbol)}`)}>
                        Analyze →
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 10 }}>
          <span className="v3-muted">Total matching: <strong className="num">{total}</strong></span>
          <div style={{ display: 'flex', gap: 6 }}>
            <button type="button" className="v3-btn" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Prev</button>
            <span className="v3-muted num" style={{ padding: '4px 8px' }}>Page {page}</span>
            <button type="button" className="v3-btn" disabled={page * 40 >= total} onClick={() => setPage((p) => p + 1)}>Next</button>
          </div>
        </div>
      </div>

      {showAdvanced && <RunProvenanceBar envelope={envelope} />}
    </div>
  );
}
