// Generates a pure random-walk (GBM) dataset ONLY to smoke-test the backtester plumbing offline.
// Files are flagged synthetic:true — the backtester prints a banner and refuses to give a verdict on them.
const fs = require('fs'); const path = require('path');
const { UNIVERSE_200 } = require('../config/universe200.cjs');
const { mulberry32 } = require('./portfolio_backtest.cjs');
const dir = process.argv[2] || path.join(__dirname, '../../data/test_fixture');
const n = +(process.argv[3] || 22);
fs.mkdirSync(dir, { recursive: true });
const rnd = mulberry32(42);
const gauss = () => Math.sqrt(-2 * Math.log(rnd() || 1e-9)) * Math.cos(2 * Math.PI * rnd());
const dates = []; const d = new Date(); d.setFullYear(d.getFullYear() - 6);
while (d <= new Date()) { if (d.getDay() % 6) dates.push(d.toISOString().split('T')[0]); d.setDate(d.getDate() + 1); }
const mkt = dates.map(() => 0.0004 + 0.009 * gauss());
function series(startPx, beta, idioVol, bias = 0) {
  let px = startPx; const bars = [];
  for (let i = 0; i < dates.length; i++) {
    const r = beta * mkt[i] + idioVol * gauss() + bias;
    const open = px * (1 + 0.003 * gauss()); const close = open * (1 + r);
    const hi = Math.max(open, close) * (1 + Math.abs(0.006 * gauss())); const lo = Math.min(open, close) * (1 - Math.abs(0.006 * gauss()));
    bars.push({ date: dates[i], open, high: hi, low: lo, close, volume: Math.round(300000 * (0.6 + rnd())) }); px = close;
  }
  return bars;
}
const save = (sym, bars) => fs.writeFileSync(path.join(dir, sym.replace(/[^A-Za-z0-9]/g, '_') + '.json'),
  JSON.stringify({ symbol: sym, fetchedAt: new Date().toISOString(), source: 'TEST-FIXTURE random walk', synthetic: true, bars }));
let nifty = 10000; save('^NSEI', dates.map((date, i) => { const o = nifty; nifty *= 1 + mkt[i]; return { date, open: o, high: Math.max(o, nifty) * 1.003, low: Math.min(o, nifty) * 0.997, close: nifty, volume: 0 }; }));
UNIVERSE_200.slice(0, n).forEach((u, i) => save(u.symbol, series(300 + 40 * i, 0.8 + (i % 7) * 0.12, 0.012 + (i % 5) * 0.002)));
console.log(`wrote ${n} symbols + ^NSEI to ${dir}`);
