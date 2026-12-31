// Disk-cached OHLCV loader. NEVER fabricates data: if bars can't be loaded it throws.
const fs = require('fs');
const path = require('path');
const YahooFinance = require('yahoo-finance2').default;
const yf = new YahooFinance({ suppressNotices: ['ripHistorical', 'yahooSurvey'] });

const DEFAULT_DIR = path.join(__dirname, '../../data/ohlcv');
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
const toYahoo = (s) => (s.startsWith('^') || s.endsWith('.NS') || s.endsWith('.BO')) ? s : `${s}.NS`;
const fileFor = (dir, sym) => path.join(dir, sym.replace(/[^A-Za-z0-9]/g, '_') + '.json');
const iso = (d) => new Date(d).toISOString().split('T')[0];

function clean(rows) {
  const seen = new Set();
  const out = [];
  for (const b of rows) {
    if (![b.open, b.high, b.low, b.close].every(Number.isFinite) || b.high < b.low || b.close <= 0) continue;
    const date = iso(b.date);
    if (seen.has(date)) continue;
    seen.add(date);
    out.push({ date, open: b.open, high: b.high, low: b.low, close: b.close, volume: b.volume || 0 });
  }
  return out.sort((a, b) => a.date.localeCompare(b.date));
}

/** @returns {{bars:Array, synthetic:boolean, source:string, fromCache:boolean}} */
async function getBars(symbol, { years = 3, maxAgeHours = 20, offline = false, refresh = false, dir = DEFAULT_DIR } = {}) {
  fs.mkdirSync(dir, { recursive: true });
  const file = fileFor(dir, symbol);
  let cached = null;
  if (fs.existsSync(file)) { try { cached = JSON.parse(fs.readFileSync(file, 'utf8')); } catch { cached = null; } }

  const wantFrom = new Date(); wantFrom.setFullYear(wantFrom.getFullYear() - years);
  const ageH = cached ? (Date.now() - new Date(cached.fetchedAt).getTime()) / 3.6e6 : Infinity;
  const covers = cached && cached.bars.length && new Date(cached.bars[0].date) <= new Date(wantFrom.getTime() + 45 * 864e5);

  if (cached && (offline || (!refresh && ageH < maxAgeHours && covers))) {
    return { bars: cached.bars, synthetic: !!cached.synthetic, source: cached.source, fromCache: true };
  }
  if (offline) throw new Error(`[ohlcvStore] ${symbol}: no cached data in ${dir} and --offline is set`);

  let lastErr;
  for (let attempt = 1; attempt <= 3; attempt++) {
    try {
      const rows = await yf.historical(toYahoo(symbol), { period1: wantFrom, period2: new Date(), interval: '1d' });
      const bars = clean(rows || []);
      if (bars.length < 100) throw new Error(`only ${bars.length} bars returned`);
      fs.writeFileSync(file, JSON.stringify({ symbol, fetchedAt: new Date().toISOString(), source: 'yahoo-finance2', synthetic: false, bars }));
      return { bars, synthetic: false, source: 'yahoo-finance2', fromCache: false };
    } catch (e) { lastErr = e; await sleep(500 * attempt); }
  }
  if (cached && cached.bars.length >= 100) {
    console.warn(`[ohlcvStore] ${symbol}: fetch failed (${lastErr?.message}); using STALE cache from ${cached.fetchedAt}`);
    return { bars: cached.bars, synthetic: !!cached.synthetic, source: cached.source + ' (stale cache)', fromCache: true };
  }
  throw new Error(`[ohlcvStore] ${symbol}: could not load data (${lastErr?.message})`);
}

// Load many symbols with light concurrency; throws if too many fail (so a run can never silently go on partial/fake data).
async function loadMany(symbols, opts = {}, { minSuccessRatio = 0.8, concurrency = 3 } = {}) {
  const out = new Map(); const failed = []; let i = 0;
  async function worker() {
    while (i < symbols.length) {
      const s = symbols[i++];
      try { out.set(s, await getBars(s, opts)); await sleep(opts.offline ? 0 : 150); }
      catch (e) { failed.push(`${s}: ${e.message.replace(/^\[ohlcvStore\] /, '')}`); }
    }
  }
  await Promise.all(Array.from({ length: concurrency }, worker));
  if (out.size < Math.max(5, Math.ceil(symbols.length * minSuccessRatio))) {
    throw new Error(`Loaded only ${out.size}/${symbols.length} symbols. Refusing to continue.\nFirst failures:\n  ` + failed.slice(0, 5).join('\n  '));
  }
  return { data: out, failed };
}

module.exports = { getBars, loadMany, DEFAULT_DIR, fileFor };
