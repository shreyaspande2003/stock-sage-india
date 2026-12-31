// End-of-day scan: run AFTER the NSE close (e.g. 16:30 IST, Mon–Fri).
//   1. loads fresh daily bars for the universe + NIFTY (completed sessions only)
//   2. runs the SAME signal pipeline the backtester uses
//   3. writes every qualifying signal to the forward log BEFORE the next open (hash-chained)
//   4. resolves earlier signals with the SAME trade engine the backtester uses
//   5. prints / sends (Telegram) an order sheet for tomorrow
//
// Usage: node server/jobs/eodScan.cjs [--capital 500000] [--limit 50] [--symbols A,B] [--dry-run] [--no-telegram] [--offline]
// Cron : 35 16 * * 1-5  cd /path/to/stock-sage-india && TZ=Asia/Kolkata node server/jobs/eodScan.cjs

require('dotenv').config();
const axios = require('axios');
const config = require('../config/v2_config.json');
const { UNIVERSE_200 } = require('../config/universe200.cjs');
const { loadMany } = require('../services/ohlcvStore.cjs');
const { makeNiftyContext, regimeOn, evaluateSignal } = require('../services/signalPipeline.cjs');
const { simulateSignal } = require('../services/tradeEngine.cjs');

function args() {
  const a = { capital: +(process.env.ACCOUNT_CAPITAL || 500000), limit: 0, symbols: null, dry: false, telegram: true, offline: false };
  const v = process.argv.slice(2);
  for (let i = 0; i < v.length; i++) {
    if (v[i] === '--capital') a.capital = +v[++i]; else if (v[i] === '--limit') a.limit = +v[++i];
    else if (v[i] === '--symbols') a.symbols = v[++i].split(',').map(s => s.trim().toUpperCase());
    else if (v[i] === '--dry-run') a.dry = true; else if (v[i] === '--no-telegram') a.telegram = false; else if (v[i] === '--offline') a.offline = true;
  }
  return a;
}

function istNow() {
  const p = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).formatToParts(new Date());
  const g = (t) => p.find(x => x.type === t).value;
  return { date: `${g('year')}-${g('month')}-${g('day')}`, minutes: (+g('hour') % 24) * 60 + +g('minute') };
}

// Never trade off a bar that is still forming: drop today's bar if the session may not be final yet.
function completedOnly(bars, now) {
  const last = bars[bars.length - 1];
  return last && last.date === now.date && now.minutes < 16 * 60 ? bars.slice(0, -1) : bars;
}

async function telegram(text) {
  const token = process.env.TELEGRAM_BOT_TOKEN, chat = process.env.TELEGRAM_CHAT_ID;
  if (!token || !chat) return false;
  for (let i = 0; i < text.length; i += 3800) {
    await axios.post(`https://api.telegram.org/bot${token}/sendMessage`, { chat_id: chat, text: text.slice(i, i + 3800), disable_web_page_preview: true });
  }
  return true;
}

const inr = (n) => '₹' + Number(n).toLocaleString('en-IN', { maximumFractionDigits: 2 });

async function main() {
  const A = args();
  const now = istNow();
  let universe = UNIVERSE_200;
  if (A.symbols) universe = A.symbols.map(s => UNIVERSE_200.find(u => u.symbol === s) || { symbol: s, sector: s });
  if (A.limit) universe = universe.slice(0, A.limit);

  console.log(`\nStockSage EOD scan — IST ${now.date}  | ${universe.length} symbols | capital ${inr(A.capital)}${A.dry ? ' | DRY RUN (nothing logged)' : ''}`);
  const { data, failed } = await loadMany([...universe.map(u => u.symbol), '^NSEI'], { years: 2, refresh: !A.offline, offline: A.offline, maxAgeHours: 0 });
  const nifty = completedOnly(data.get('^NSEI').bars, now);
  data.delete('^NSEI');
  const T = nifty[nifty.length - 1].date;
  const niftyCtx = makeNiftyContext(nifty);
  const reg = regimeOn(niftyCtx, T);
  if (!reg) throw new Error('Not enough NIFTY history to classify the regime.');
  console.log(`Session: ${T} | Regime: ${reg.regime} (score ${reg.score}) | ${failed.length} symbols failed to load`);

  // ── 1. scan ──
  const found = [];
  let stale = 0;
  for (const u of universe) {
    const d = data.get(u.symbol); if (!d) continue;
    const bars = completedOnly(d.bars, now);
    if (bars[bars.length - 1].date !== T) { stale++; continue; }
    const sig = evaluateSignal(bars, { niftyCtx, regime: reg.regime });
    if (sig.eligible) found.push({ ...sig, symbol: u.symbol, sector: u.sector });
  }
  found.sort((a, b) => b.score - a.score);
  if (stale) console.log(`(${stale} symbols skipped: last bar is not ${T})`);

  // ── 2. log EVERY qualifying signal (forward test of the signal itself, independent of sizing/caps) ──
  let logger = null;
  if (!A.dry) {
    logger = require('../db/signalLogger.cjs');
    for (const s of found) {
      const r = logger.logSignal({ symbol: s.symbol, signalDate: T, setup: s.setup, score: s.score, entryPrice: s.close, orderType: s.orderType,
        triggerPrice: s.trigger, stopLoss: s.stop, target1: s.t1, target2: s.t2, atr: s.atr, marketRegime: s.regime, source: 'EOD_SCAN' });
      s.logged = r.logged;
    }
  }

  // ── 3. resolve earlier signals with the shared trade engine ──
  let resolvedMsg = '';
  if (logger) {
    const pending = logger.getPendingSignals().filter(p => p.signal_date < T);
    let closed = 0, nofill = 0;
    for (const p of pending) {
      let bars = data.get(p.symbol)?.bars;
      if (!bars) { try { bars = (await loadMany([p.symbol], { years: 2, refresh: true, offline: A.offline }, { minSuccessRatio: 0 })).data.get(p.symbol)?.bars; } catch { /* leave pending */ } }
      if (!bars) continue;
      bars = completedOnly(bars, now);
      const idx = bars.findIndex(b => b.date === p.signal_date);
      if (idx < 0) continue;
      const res = simulateSignal(bars, idx, { symbol: p.symbol, setup: p.setup, orderType: p.order_type || 'MARKET', trigger: p.trigger_price ?? p.entry_price,
        stop: p.stop_loss, t1: p.target1, t2: p.target2, atr: p.atr });
      if (res.status === 'NO_FILL') { logger.applyResolution(p.signal_uuid, { status: 'NO_FILL', date: T, reason: res.reason }); nofill++; }
      else if (res.status === 'CLOSED') {
        const t = res.trade; const last = t.legs[t.legs.length - 1];
        logger.applyResolution(p.signal_uuid, { status: 'CLOSED', date: t.exitDate, price: last.price, pnlPct: t.pnlPct, rMultiple: t.rMultiple, reason: t.reason }); closed++;
      }
    }
    resolvedMsg = `Resolved: ${closed} closed, ${nofill} never filled, ${pending.length - closed - nofill} still open/pending.`;
  }

  // ── 4. order sheet (sizing + risk caps) ──
  const risk = config.risk, maxNew = config.regime.entries_allowed[reg.regime], regimeMult = risk.regime_mult[reg.regime];
  const sectorCount = new Map(); const sheet = [];
  for (const s of found) {
    if (sheet.length >= maxNew) break;
    if ((sectorCount.get(s.sector) || 0) >= risk.max_per_sector) continue;
    const entry = s.trigger, rps = entry - s.stop;
    if (rps <= 0) continue;
    let shares = Math.floor((A.capital * (risk.max_risk_pct_per_trade / 100) * regimeMult) / rps);
    shares = Math.min(shares, Math.floor((A.capital * risk.max_position_pct_capital / 100) / entry));
    if (shares < 1) continue;
    const k = risk.min_rr_t1, skipAbove = (s.t1 + k * s.stop) / (1 + k);      // above this the R:R falls under the minimum
    sectorCount.set(s.sector, (sectorCount.get(s.sector) || 0) + 1);
    sheet.push({ ...s, shares, skipAbove, riskINR: Math.round(shares * rps) });
  }

  const lines = [`StockSage EOD ${T} | Regime ${reg.regime}`, `${found.length} signals, ${sheet.length} on tomorrow's order sheet (max ${maxNew} new, ${risk.max_per_sector}/sector, 1% risk × ${regimeMult} regime size).`, ''];
  if (reg.regime === 'RISK_OFF') lines.push('RISK_OFF: no new entries. Cash is a position.');
  for (const s of sheet) {
    lines.push(`${s.symbol} (${s.setup}, score ${s.score}, RS ${Math.round(s.rsScore * 100)})`,
      `  ${s.orderType === 'BUY_STOP' ? 'BUY-STOP at' : 'BUY at open ≈'} ${inr(s.trigger)} | SKIP if it opens above ${inr(s.skipAbove)}`,
      `  Stop ${inr(s.stop)} | T1 ${inr(s.t1)} (sell half, stop→breakeven) | T2 ${inr(s.t2)} | time-stop ${risk.time_stop_days}d`,
      `  Qty ${s.shares} | risk ${inr(s.riskINR)} (${(s.riskINR / A.capital * 100).toFixed(2)}% of capital)`, '');
  }
  if (!sheet.length && reg.regime !== 'RISK_OFF') lines.push('No qualifying setups. Do nothing — that is the strategy working.');
  if (resolvedMsg) lines.push(resolvedMsg);
  if (logger) { const c = logger.verifyChain(); lines.push(`Log chain: ${c.valid ? 'OK' : 'BROKEN at ' + c.brokenAt} (${c.entries} entries)${c.head ? ' head ' + c.head.slice(0, 12) : ''} — commit data/signals_chain.ndjson to git.`); }
  lines.push('Research tool, not investment advice. Forward results so far prove nothing until 100+ closed signals.');

  const text = lines.join('\n');
  console.log('\n' + text + '\n');
  if (A.telegram && !A.dry) { try { console.log(await telegram(text) ? 'Telegram sent.' : 'Telegram not configured (set TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID).'); } catch (e) { console.warn('Telegram failed:', e.message); } }
}

main().catch(e => { console.error('\n✖ ' + e.message + '\n'); process.exit(1); });
