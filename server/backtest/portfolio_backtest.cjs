// StockSage — event-driven portfolio backtest (rewrite).
//
// What changed vs. the old script (see README_BACKTEST.md):
//  • NO synthetic-data fallback. Missing data => hard error. Banner states the exact data source.
//  • Tests the SAME signal code path as the live scanner (services/signalPipeline) incl. real RS and the playbook's own
//    entry/stop/T1/T2 (the old test hard-coded 1.8/3.0/5.5 ATR and ignored the playbook).
//  • Shared trade engine (services/tradeEngine): delivery STT both sides, circuit-veto bug fixed, partial exits no longer
//    counted as separate trades, R-multiples net of all costs, time-stops at next open.
//  • Random-entry baseline: N seeded runs (distribution, not one lucky draw), same sizing/regime/exits, entries random.
//  • Nifty buy-and-hold benchmark, in-sample / out-of-sample split, post-tax estimate, explicit pass/fail checklist.
//
// Usage: node server/backtest/portfolio_backtest.cjs --years 5 --limit 60 --baseline-runs 100
//        add --offline to use only cached data in data/ohlcv ; --refresh to force re-download.

const fs = require('fs');
const path = require('path');
const { ATR } = require('technicalindicators');
const config = require('../config/v2_config.json');
const { UNIVERSE_200 } = require('../config/universe200.cjs');
const { loadMany } = require('../services/ohlcvStore.cjs');
const { makeNiftyContext, regimeOn, minScoreFor, passesUniverse, evaluateSignal, SIGNAL_WINDOW_BARS } = require('../services/signalPipeline.cjs');
const T = require('../services/tradeEngine.cjs');

// ───────────────────────── CLI ─────────────────────────
function parseArgs(argv) {
  const a = { years: 5, capital: 500000, baselineRuns: 100, limit: 0, universe: 'universe200', offline: false, refresh: false,
    dataDir: undefined, minScore: undefined, seed: 1, json: path.join(__dirname, '../../data/backtest_report.json') };
  for (let i = 0; i < argv.length; i++) {
    const k = argv[i];
    const v = () => argv[++i];
    if (k === '--years') a.years = +v(); else if (k === '--capital') a.capital = +v();
    else if (k === '--baseline-runs') a.baselineRuns = +v(); else if (k === '--limit') a.limit = +v();
    else if (k === '--universe') a.universe = v(); else if (k === '--offline') a.offline = true;
    else if (k === '--refresh') a.refresh = true; else if (k === '--data-dir') a.dataDir = v();
    else if (k === '--min-score') a.minScore = +v(); else if (k === '--seed') a.seed = +v(); else if (k === '--json') a.json = v();
  }
  return a;
}

function mulberry32(seed) {
  return function () { let t = (seed += 0x6D2B79F5); t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}
const pct = (arr, p) => { if (!arr.length) return NaN; const s = [...arr].sort((x, y) => x - y); return s[Math.min(s.length - 1, Math.floor(p * s.length))]; };
const f2 = (n) => (Number.isFinite(n) ? Math.round(n * 100) / 100 : n);

// ───────────────────────── Precompute ─────────────────────────
function buildContext(dataMap, niftyBars, opts) {
  const nifty = makeNiftyContext(niftyBars);
  const sectorOf = new Map(UNIVERSE_200.map(u => [u.symbol, u.sector]));
  const WARM = 250;
  const syms = new Map();
  const dateSet = new Set();
  for (const [sym, { bars }] of dataMap) {
    syms.set(sym, { bars, idx: new Map(bars.map((b, i) => [b.date, i])) });
    bars.forEach(b => dateSet.add(b.date));
  }
  const allDates = [...dateSet].sort();
  // simulation range = last `years` of dates that exist in Nifty too (needed for regime/benchmark)
  const first = new Date(); first.setFullYear(first.getFullYear() - opts.years);
  const firstIso = first.toISOString().split('T')[0];
  const simDates = allDates.filter(d => d >= firstIso && nifty.idxByDate.has(d));

  // causal ATR(14) per symbol (Wilder, only depends on past bars)
  const atrBy = new Map();
  for (const [sym, s] of syms) {
    const r = ATR.calculate({ high: s.bars.map(b => b.high), low: s.bars.map(b => b.low), close: s.bars.map(b => b.close), period: 14 });
    const off = s.bars.length - r.length;
    atrBy.set(sym, (i) => r[i - off]);
  }

  // signals (strategy) + base-eligibility (baseline) per symbol/date
  const signals = new Map();        // date -> [signal]
  const baseEligible = new Map();   // date -> [{symbol, atr, close}]
  let eligibleCount = 0, signalCount = 0, done = 0;
  const t0 = Date.now();
  for (const [sym, s] of syms) {
    for (const date of simDates) {
      const i = s.idx.get(date);
      if (i === undefined || i < WARM) continue;
      const reg = regimeOn(nifty, date);
      if (!reg || config.regime.entries_allowed[reg.regime] === 0) continue;
      const hist = s.bars.slice(Math.max(0, i - SIGNAL_WINDOW_BARS + 1), i + 1);
      if (!passesUniverse(hist)) continue;
      const atr = atrBy.get(sym)(i);
      if (!atr) continue;
      (baseEligible.get(date) || baseEligible.set(date, []).get(date)).push({ symbol: sym, atr, close: s.bars[i].close });
      eligibleCount++;
      // cheap pre-filter: obviously below EMA50 area can never pass the stage-2 gate
      const sig = evaluateSignal(s.bars.slice(0, i + 1), { niftyCtx: nifty, regime: reg.regime, minScore: opts.minScore ?? minScoreFor(reg.regime) });
      if (sig.eligible) { sig.symbol = sym; (signals.get(date) || signals.set(date, []).get(date)).push(sig); signalCount++; }
    }
    done++;
    if (done % 10 === 0 || done === syms.size) process.stdout.write(`\r  signals: ${done}/${syms.size} symbols  (${Math.round((Date.now() - t0) / 1000)}s)   `);
  }
  process.stdout.write('\n');
  return { syms, simDates, nifty, sectorOf, signals, baseEligible, eligibleCount, signalCount };
}

// ───────────────────────── Portfolio simulation ─────────────────────────
function runSimulation(ctx, { capital, mode, seed = 1, entryProb = 0 }) {
  const rnd = mulberry32(seed);
  const risk = config.risk;
  const stepCfg = T.stepConfig();
  let cash = capital;
  const positions = new Map();
  const trades = [];
  const curve = [];
  const skips = {};
  const skip = (r) => { skips[r] = (skips[r] || 0) + 1; };
  let peak = capital, frozenSince = -1, breakerState = 'NORMAL', maxDD = 0;
  let prevEquity = capital;
  let pending = [];

  const mark = (date) => {
    let v = cash;
    for (const [sym, p] of positions) {
      const s = ctx.syms.get(sym); const i = s.idx.get(date);
      if (i !== undefined) p.lastClose = s.bars[i].close;
      v += p.remaining * p.lastClose;
    }
    return v;
  };

  const settle = (pos, exits, date) => {
    cash += T.settleExits(pos, exits, date);
    if (pos.closed) { trades.push(T.summarizeTrade(pos, date)); positions.delete(pos.symbol); }
  };

  for (let k = 0; k < ctx.simDates.length; k++) {
    const date = ctx.simDates[k];

    // a) manage open positions on today's bar
    for (const pos of [...positions.values()]) {
      const s = ctx.syms.get(pos.symbol); const i = s.idx.get(date);
      if (i === undefined) continue;
      settle(pos, T.stepPosition(pos, s.bars[i], s.bars[i - 1].close, stepCfg), date);
    }

    // b) fill orders generated at yesterday's close (sized on yesterday's equity)
    const heatNow = () => { let h = 0; for (const p of positions.values()) h += p.remaining * Math.max(0, p.entryPrice - p.stop); return h; };
    const mult = breakerState === 'FREEZE' ? 0 : breakerState === 'REDUCED' ? risk.circuit_breaker.level_1_size_reduction : 1;
    for (const o of pending) {
      const s = ctx.syms.get(o.symbol); const i = s.idx.get(date);
      if (i === undefined || positions.has(o.symbol)) { skip('NO_BAR_OR_HELD'); continue; }
      if (mult === 0) { skip('BREAKER_FREEZE'); continue; }
      const bar = s.bars[i];
      const fill = T.resolveEntryFill(bar, o.signalClose, { type: o.orderType, trigger: o.trigger });
      if (!fill.filled) { skip(fill.reason); continue; }
      const entryPrice = T.slip(fill.rawPrice, 'BUY');
      const rps = entryPrice - o.stop;
      if (rps <= 0 || entryPrice >= o.t1) { skip('INVALID_AFTER_GAP'); continue; }
      if ((o.t1 - entryPrice) / rps < risk.min_rr_t1) { skip('RR_DEGRADED'); continue; }

      let shares = Math.floor((prevEquity * (risk.max_risk_pct_per_trade / 100) * o.regimeMult * mult) / rps);
      shares = Math.min(shares, Math.floor((prevEquity * (risk.max_position_pct_capital / 100)) / entryPrice));
      const heatRoom = prevEquity * (risk.max_portfolio_heat_pct / 100) - heatNow();
      if (shares * rps > heatRoom) shares = Math.floor(Math.max(0, heatRoom) / rps);
      while (shares > 0 && shares * entryPrice + T.calcCosts(shares * entryPrice, 'BUY') > cash) shares--;
      if (shares < 1) { skip('SIZE_ZERO_OR_HEAT'); continue; }

      const entryCosts = T.calcCosts(shares * entryPrice, 'BUY');
      cash -= shares * entryPrice + entryCosts;
      const pos = T.openPosition({ symbol: o.symbol, setup: o.setup, entryDate: date, entryPrice, shares, stop: o.stop, t1: o.t1, t2: o.t2, atr: o.atr, entryCosts, regime: o.regime });
      positions.set(o.symbol, pos);
      settle(pos, T.stepPosition(pos, bar, o.signalClose, stepCfg), date);   // entry bar can stop/target too
    }
    pending = [];

    // c) mark to market, drawdown, circuit breaker (with cooldown re-baseline so a freeze can't last forever)
    const equity = mark(date);
    if (equity > peak) peak = equity;
    const dd = ((peak - equity) / peak) * 100;
    if (dd > maxDD) maxDD = dd;
    const cb = risk.circuit_breaker;
    if (breakerState === 'FREEZE') {
      if (k - frozenSince >= cb.freeze_cooldown_days) { peak = equity; breakerState = 'REDUCED'; }
    } else if (dd >= cb.level_2_drawdown_pct) { breakerState = 'FREEZE'; frozenSince = k; }
    else if (dd >= cb.level_1_drawdown_pct) breakerState = 'REDUCED';
    else if (breakerState === 'REDUCED' && dd < cb.level_1_drawdown_pct / 2) breakerState = 'NORMAL';
    prevEquity = equity;
    curve.push({ date, equity, invested: equity - cash });

    // d) generate tomorrow's orders from today's close
    if (k === ctx.simDates.length - 1) break;
    const reg = regimeOn(ctx.nifty, date);
    if (!reg || breakerState === 'FREEZE') continue;
    const maxNew = config.regime.entries_allowed[reg.regime];
    const slots = risk.max_positions.swing - positions.size;
    if (maxNew <= 0 || slots <= 0) continue;
    const regimeMult = risk.regime_mult[reg.regime];

    let cands;
    if (mode === 'STRATEGY') cands = (ctx.signals.get(date) || []).map(sg => ({ ...sg, regimeMult }));
    else {
      cands = [];
      for (const e of ctx.baseEligible.get(date) || []) {
        if (rnd() >= entryProb) continue;
        cands.push({ symbol: e.symbol, setup: 'RANDOM', score: rnd() * 100, regime: reg.regime, regimeMult, orderType: 'MARKET',
          trigger: e.close, signalClose: e.close, stop: e.close - 1.8 * e.atr, t1: e.close + 2.7 * e.atr, t2: e.close + 4.5 * e.atr, atr: e.atr });
      }
    }
    cands = cands.filter(c => !positions.has(c.symbol)).sort((a, b) => b.score - a.score || a.symbol.localeCompare(b.symbol));
    const sectorCount = new Map();
    for (const p of positions.values()) { const sc = ctx.sectorOf.get(p.symbol) || p.symbol; sectorCount.set(sc, (sectorCount.get(sc) || 0) + 1); }
    for (const c of cands) {
      if (pending.length >= Math.min(maxNew, slots)) break;
      const sc = ctx.sectorOf.get(c.symbol) || c.symbol;
      if ((sectorCount.get(sc) || 0) >= risk.max_per_sector) { skip('SECTOR_CAP'); continue; }
      sectorCount.set(sc, (sectorCount.get(sc) || 0) + 1);
      pending.push({ ...c, signalClose: c.signalClose ?? c.close });
    }
  }

  // close anything still open at the final close so every position is in the trade statistics
  const lastDate = ctx.simDates[ctx.simDates.length - 1];
  for (const pos of [...positions.values()]) {
    const s = ctx.syms.get(pos.symbol); const i = s.idx.get(lastDate) ?? s.bars.length - 1;
    settle(pos, [{ shares: pos.remaining, rawPrice: s.bars[i].close, reason: 'END_OF_TEST' }], lastDate);
    pos.closed = true;
  }
  return { capital, trades, curve, skips, maxDD };
}

// ───────────────────────── Metrics ─────────────────────────
function tradeStats(trades) {
  const n = trades.length;
  const wins = trades.filter(t => t.pnl > 0), losses = trades.filter(t => t.pnl <= 0);
  const gp = wins.reduce((s, t) => s + t.pnl, 0), gl = Math.abs(losses.reduce((s, t) => s + t.pnl, 0));
  return {
    trades: n, winRatePct: n ? f2(wins.length / n * 100) : 0,
    profitFactor: gl > 0 ? f2(gp / gl) : (gp > 0 ? Infinity : 0),
    avgWinINR: wins.length ? Math.round(gp / wins.length) : 0, avgLossINR: losses.length ? Math.round(gl / losses.length) : 0,
    expectancyR: n ? f2(trades.reduce((s, t) => s + t.rMultiple, 0) / n) : 0,
    expectancyINR: n ? Math.round(trades.reduce((s, t) => s + t.pnl, 0) / n) : 0,
    avgDaysHeld: n ? f2(trades.reduce((s, t) => s + t.daysHeld, 0) / n) : 0,
    friction: Math.round(trades.reduce((s, t) => s + t.friction, 0)),
    netPnl: Math.round(trades.reduce((s, t) => s + t.pnl, 0)),
  };
}

function summarize(res, ctx) {
  const { curve, capital, trades } = res;
  const final = curve.length ? curve[curve.length - 1].equity : capital;
  const days = (new Date(curve[curve.length - 1].date) - new Date(curve[0].date)) / 864e5;
  const rets = []; for (let i = 1; i < curve.length; i++) rets.push(curve[i].equity / curve[i - 1].equity - 1);
  const mean = rets.reduce((a, b) => a + b, 0) / (rets.length || 1);
  const sd = Math.sqrt(rets.reduce((a, b) => a + (b - mean) ** 2, 0) / (rets.length || 1));
  const netPnl = trades.reduce((s, t) => s + t.pnl, 0);
  const tax = Math.max(0, netPnl) * (config.tax.stcg_pct / 100);
  const splitDate = ctx.simDates[Math.floor(ctx.simDates.length * 0.6)];
  return {
    netReturnPct: f2((final / capital - 1) * 100),
    postTaxReturnPct: f2(((final - tax) / capital - 1) * 100),
    cagrPct: f2((Math.pow(final / capital, 365 / Math.max(days, 1)) - 1) * 100),
    maxDrawdownPct: f2(res.maxDD),
    sharpe: sd > 0 ? f2((mean / sd) * Math.sqrt(252)) : 0,
    avgExposurePct: f2(curve.reduce((s, c) => s + c.invested / c.equity, 0) / curve.length * 100),
    ...tradeStats(trades),
    inSample: tradeStats(trades.filter(t => t.entryDate < splitDate)),
    outOfSample: tradeStats(trades.filter(t => t.entryDate >= splitDate)),
    splitDate, skips: res.skips,
  };
}

function niftyBenchmark(ctx) {
  const bars = ctx.nifty.bars.filter(b => b.date >= ctx.simDates[0] && b.date <= ctx.simDates[ctx.simDates.length - 1]);
  let peak = 0, dd = 0; for (const b of bars) { peak = Math.max(peak, b.close); dd = Math.max(dd, (peak - b.close) / peak * 100); }
  const ret = (bars[bars.length - 1].close / bars[0].close - 1) * 100;
  const days = (new Date(bars[bars.length - 1].date) - new Date(bars[0].date)) / 864e5;
  return { returnPct: f2(ret), cagrPct: f2((Math.pow(1 + ret / 100, 365 / days) - 1) * 100), maxDrawdownPct: f2(dd) };
}

// ───────────────────────── Main ─────────────────────────
async function main() {
  const args = parseArgs(process.argv.slice(2));
  let symbols = args.universe === 'universe200' ? UNIVERSE_200.map(u => u.symbol)
    : args.universe === 'default15' ? ['RELIANCE', 'TCS', 'HDFCBANK', 'INFY', 'ICICIBANK', 'HINDUNILVR', 'ITC', 'SBIN', 'BHARTIARTL', 'BAJFINANCE', 'LT', 'TRENT', 'DIXON', 'HAL', 'BEL']
    : args.universe.split(',').map(s => s.trim().toUpperCase());
  if (args.limit) symbols = symbols.slice(0, args.limit);

  console.log('='.repeat(92));
  console.log(' STOCKSAGE BACKTEST (rewrite) — real data only, shared live code path, full Indian costs');
  console.log('='.repeat(92));
  const loadOpts = { years: args.years + 1.2, offline: args.offline, refresh: args.refresh, dir: args.dataDir };
  const { data, failed } = await loadMany([...symbols, '^NSEI'], loadOpts);
  const niftyEntry = data.get('^NSEI');
  if (!niftyEntry) throw new Error('NIFTY (^NSEI) data is required for regime, RS and the benchmark.');
  data.delete('^NSEI');

  const synthetic = [...data.values(), niftyEntry].some(d => d.synthetic);
  const sources = [...new Set([...data.values()].map(d => d.source))].join(', ');
  console.log(` DATA SOURCE : ${sources}${synthetic ? '   *** SYNTHETIC TEST DATA — RESULTS ARE MEANINGLESS ***' : ''}`);
  console.log(` SYMBOLS     : ${data.size} loaded${failed.length ? `, ${failed.length} failed` : ''} | capital ₹${args.capital.toLocaleString('en-IN')} | window ${args.years}y`);
  console.log(' CAVEAT      : universe = TODAY\'s liquid leaders (survivorship bias) → results are an OPTIMISTIC upper bound.');
  console.log('               Earnings-date skip and ASM/GSM/T2T filters are NOT modelled.\n');

  const ctx = buildContext(data, niftyEntry.bars, args);
  if (!ctx.simDates.length) throw new Error('No overlapping dates between symbols and NIFTY in the requested window.');
  console.log(` Strategy signals: ${ctx.signalCount} over ${ctx.eligibleCount} eligible symbol-days\n`);

  const strat = runSimulation(ctx, { capital: args.capital, mode: 'STRATEGY' });
  const S = summarize(strat, ctx);
  const entryProb = ctx.eligibleCount ? ctx.signalCount / ctx.eligibleCount : 0;
  const base = [];
  for (let r = 0; r < args.baselineRuns; r++) base.push(summarize(runSimulation(ctx, { capital: args.capital, mode: 'RANDOM', seed: args.seed + r, entryProb }), ctx));
  const B = base.map(b => b.netReturnPct);
  const nifty = niftyBenchmark(ctx);
  const rank = base.length ? base.filter(b => b.netReturnPct < S.netReturnPct).length / base.length * 100 : NaN;

  const row = (l, a, b) => console.log(` ${l.padEnd(34)} ${String(a).padEnd(16)} ${b === undefined ? '' : b}`);
  console.log(` ${'METRIC'.padEnd(34)} ${'STRATEGY'.padEnd(16)} RANDOM BASELINE (median [p5–p95], n=${args.baselineRuns})`);
  console.log(' ' + '-'.repeat(90));
  const bm = (key) => base.length ? `${f2(pct(base.map(b => b[key]), .5))}  [${f2(pct(base.map(b => b[key]), .05))} – ${f2(pct(base.map(b => b[key]), .95))}]` : 'n/a';
  row('Net return % (after all costs)', S.netReturnPct, bm('netReturnPct'));
  row('Post-tax return % (approx)', S.postTaxReturnPct, bm('postTaxReturnPct'));
  row('CAGR %', S.cagrPct, bm('cagrPct'));
  row('Max drawdown %', S.maxDrawdownPct, bm('maxDrawdownPct'));
  row('Sharpe (daily, rf=0)', S.sharpe, bm('sharpe'));
  row('Trades (whole positions)', S.trades, bm('trades'));
  row('Win rate %', S.winRatePct, bm('winRatePct'));
  row('Profit factor', S.profitFactor, bm('profitFactor'));
  row('Expectancy (R, net of costs)', S.expectancyR, bm('expectancyR'));
  row('Expectancy (₹/trade)', S.expectancyINR, bm('expectancyINR'));
  row('Avg days held', S.avgDaysHeld, bm('avgDaysHeld'));
  row('Total friction paid (₹)', S.friction, bm('friction'));
  console.log(' ' + '-'.repeat(90));
  row('NIFTY 50 buy & hold', `${nifty.returnPct}% (CAGR ${nifty.cagrPct}%)`, `max DD ${nifty.maxDrawdownPct}%`);
  row('Strategy beat X% of random runs', f2(rank));
  console.log(`\n In-sample  (to ${S.splitDate}): ${S.inSample.trades} trades | PF ${S.inSample.profitFactor} | exp ${S.inSample.expectancyR}R`);
  console.log(` Out-of-sample (after)        : ${S.outOfSample.trades} trades | PF ${S.outOfSample.profitFactor} | exp ${S.outOfSample.expectancyR}R`);
  console.log(` Skipped orders: ${JSON.stringify(S.skips)}\n`);

  const checks = [
    ['≥ 100 completed trades', S.trades >= 100],
    ['Net return > 0 after costs and > Nifty buy&hold', S.netReturnPct > 0 && S.netReturnPct > nifty.returnPct],
    ['Out-of-sample expectancy > 0R and PF > 1.2', S.outOfSample.expectancyR > 0 && S.outOfSample.profitFactor > 1.2],
    ['Beats ≥ 90% of random-entry runs', rank >= 90],
    ['Max drawdown < 20%', S.maxDrawdownPct < 20],
  ];
  console.log(' EDGE CHECKLIST'); checks.forEach(([l, ok]) => console.log(`   ${ok ? '✅' : '❌'} ${l}`));
  const passed = checks.every(c => c[1]) && !synthetic;
  console.log('\n ' + '='.repeat(90));
  console.log(synthetic ? ' VERDICT: INVALID — synthetic data was used.'
    : passed ? ' VERDICT: passed the statistical screen. That is NOT proof of future profit — forward paper-trade ≥ 3 months before any real money.'
      : ' VERDICT: EDGE NOT ESTABLISHED. Do not trade this with real money.');
  console.log(' ' + '='.repeat(90));

  fs.mkdirSync(path.dirname(args.json), { recursive: true });
  fs.writeFileSync(args.json, JSON.stringify({ generatedAt: new Date().toISOString(), args, dataSource: sources, synthetic, nifty, strategy: S,
    baseline: { runs: base.length, netReturn: { p5: pct(B, .05), p50: pct(B, .5), p95: pct(B, .95) }, strategyPercentile: rank }, checks: checks.map(([l, ok]) => ({ check: l, ok })), passed,
    recentTrades: strat.trades.slice(-25) }, (k, v) => (v === Infinity ? 'Infinity' : v), 2));
  console.log(`\n Report written to ${args.json}\n`);
}

if (require.main === module) main().catch(e => { console.error('\n✖ ' + e.message + '\n'); process.exit(1); });

module.exports = { runSimulation, buildContext, summarize, tradeStats, mulberry32 };
