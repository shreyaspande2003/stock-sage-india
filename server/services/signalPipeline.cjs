// Single source of truth for "is there a tradable signal on this bar?"
// Used by BOTH the backtester and the EOD scanner so what is tested is what is traded.
// Causal by construction: only bars up to and including the evaluated bar are read.

const { EMA } = require('technicalindicators');
const { calculateIndicators } = require('./technicalAnalysis.cjs');
const { buildSwingPlaybook } = require('./swingEngine.cjs');
const { analyzeMultiTimeframe } = require('./profitMaximizerEngine.cjs');
const { computeRelativeStrength } = require('./rsEngine.cjs');
const config = require('../config/v2_config.json');

const SIGNAL_WINDOW_BARS = 250; // ~1 trading year; live fetches '1y' so the window matches

// ── Regime (causal, from NIFTY bars only; the live dashboard also blends in VIX/breadth) ──
function buildRegimeSeries(niftyBars) {
  const closes = niftyBars.map(b => b.close);
  const e20 = EMA.calculate({ period: 20, values: closes });
  const e50 = EMA.calculate({ period: 50, values: closes });
  const e200 = EMA.calculate({ period: 200, values: closes });
  const off = (arr) => closes.length - arr.length;
  const byDate = new Map();
  for (let i = 0; i < closes.length; i++) {
    const a = e20[i - off(e20)], b = e50[i - off(e50)], c = e200[i - off(e200)];
    if (a === undefined || b === undefined || c === undefined) continue;
    const px = closes[i];
    let score = 0;
    score += px > a ? 1 : -1;
    score += px > b ? 1 : -1;
    score += px > c ? 1 : -2;
    score += a > b ? 1 : -1;
    const regime = score >= config.regime.risk_on_min ? 'RISK_ON' : score <= config.regime.risk_off_max ? 'RISK_OFF' : 'NEUTRAL';
    byDate.set(niftyBars[i].date, { regime, score });
  }
  return byDate;
}

function makeNiftyContext(niftyBars) {
  const idxByDate = new Map(niftyBars.map((b, i) => [b.date, i]));
  return { bars: niftyBars, idxByDate, regimeByDate: buildRegimeSeries(niftyBars) };
}

function regimeOn(niftyCtx, date) {
  return niftyCtx.regimeByDate.get(date) || null;
}

function minScoreFor(regime, base = config.scoring.min_score) {
  return base + (config.regime.min_score_add[regime] ?? 0);
}

function avgTurnover20(bars) {
  const last = bars.slice(-20);
  if (last.length < 20) return 0;
  return last.reduce((s, b) => s + b.close * b.volume, 0) / 20;
}

// Cheap universe filters shared with the backtester's pre-filter.
function passesUniverse(bars) {
  const last = bars[bars.length - 1];
  if (!last || last.close < config.universe.min_price) return false;
  return avgTurnover20(bars) >= config.universe.min_avg_traded_value_cr * 1e7;
}

/**
 * Evaluate one symbol as of the last bar in `bars` (full history up to that day; window is sliced here).
 * @returns {{eligible:boolean, reason?:string, ...signal}}
 */
function evaluateSignal(bars, { niftyCtx, regime, minScore } = {}) {
  const window = bars.slice(-SIGNAL_WINDOW_BARS);
  if (window.length < 120) return { eligible: false, reason: 'INSUFFICIENT_HISTORY' };
  const last = window[window.length - 1];
  if (!passesUniverse(window)) return { eligible: false, reason: 'UNIVERSE_FILTER' };
  if (config.regime.entries_allowed[regime] === 0) return { eligible: false, reason: 'REGIME_NO_ENTRIES' };

  const mtf = analyzeMultiTimeframe(window);
  if (!mtf.weeklyAligned) return { eligible: false, reason: 'WEEKLY_NOT_ALIGNED' };

  let rsScore = 0.5;
  if (niftyCtx) {
    const ni = niftyCtx.idxByDate.get(last.date);
    if (ni !== undefined) {
      const nWin = niftyCtx.bars.slice(Math.max(0, ni - SIGNAL_WINDOW_BARS + 1), ni + 1);
      rsScore = computeRelativeStrength(window, nWin).rsScore;
    }
  }

  const technicals = calculateIndicators(window, { rsScore });
  if (technicals.error) return { eligible: false, reason: 'NO_INDICATORS' };

  const playbook = buildSwingPlaybook({ price: last.close }, technicals, window, regime);
  const need = minScore ?? minScoreFor(regime);
  const ema50 = technicals.indicators?.ema?.ema50 || 0;
  const stage2 = ema50 > 0 ? last.close >= ema50 * 0.99 : false;

  if (playbook.setup === 'WAIT' || !playbook.tradeWorthy) return { eligible: false, reason: 'NO_SETUP' };
  if (playbook.qualityScore < need) return { eligible: false, reason: 'SCORE_TOO_LOW' };
  if (!stage2) return { eligible: false, reason: 'BELOW_EMA50' };

  const lv = playbook.levels;
  const breakout = playbook.setup.includes('BREAKOUT');
  return {
    eligible: true,
    date: last.date,
    close: last.close,
    setup: playbook.setup,
    score: playbook.qualityScore,
    rsScore,
    regime,
    orderType: breakout && lv.entry > last.close ? 'BUY_STOP' : 'MARKET',
    trigger: lv.entry,
    stop: lv.stop, t1: lv.t1, t2: lv.t2,
    atr: playbook.atr,
    rr: playbook.riskRewardT1,
    why: playbook.why,
  };
}

module.exports = {
  SIGNAL_WINDOW_BARS, makeNiftyContext, regimeOn, minScoreFor, passesUniverse, avgTurnover20, evaluateSignal, buildRegimeSeries,
};
