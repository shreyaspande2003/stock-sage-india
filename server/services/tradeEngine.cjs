// Trade execution core — shared by the backtester, the forward-signal resolver and the tests.
// One implementation of fills, costs, stops and targets so backtest == live tracking.
//
// Execution rules (all deliberately pessimistic):
//  • Entries fill at next session's open (market) or via buy-stop trigger; slippage applied both sides.
//  • Upper-circuit-locked entries are unfillable; lower-circuit-locked exits are deferred.
//  • Stop gap-through fills at the OPEN, never at the stop price.
//  • If a bar touches both stop and T1, the stop is assumed to hit first.
//  • After T1 (50% sold) the stop moves to break-even+buffer and only becomes active from the NEXT bar.
//  • Time stops exit at the NEXT open (not at the close that triggered them).
//  • Delivery STT is charged on BOTH buy and sell.

const config = require('../config/v2_config.json');

const r2 = (n) => Math.round(n * 100) / 100;

function calcCosts(value, side, c = config.costs) {
  const brokerage = Math.min(value * (c.brokerage_pct / 100), c.brokerage_cap_per_order);
  const exchange = value * (c.exchange_turnover_pct / 100);
  const gst = (brokerage + exchange) * (c.gst_pct / 100);
  const stt = value * (c.stt_delivery_pct_per_side / 100);          // both sides for delivery
  const stamp = side === 'BUY' ? value * (c.stamp_duty_buy_pct / 100) : 0;
  const dp = side === 'SELL' ? c.dp_charges_flat_per_sell : 0;
  return brokerage + exchange + gst + stt + stamp + dp;
}

function slip(price, side, pct = config.costs.slippage_pct_per_side) {
  const s = price * (pct / 100);
  return side === 'BUY' ? price + s : price - s;
}

// A bar with no range that moved ~5%+ is treated as circuit-locked (covers 5/10/20% bands conservatively).
function isUpperCircuitLocked(bar, prevClose) {
  return prevClose > 0 && bar.high === bar.low && bar.close / prevClose - 1 >= 0.049;
}
function isLowerCircuitLocked(bar, prevClose) {
  return prevClose > 0 && bar.high === bar.low && bar.close / prevClose - 1 <= -0.049;
}

// order: { type: 'MARKET' | 'BUY_STOP', trigger }
function resolveEntryFill(bar, prevClose, order) {
  if (!bar || !(bar.open > 0)) return { filled: false, reason: 'NO_BAR' };
  if (isUpperCircuitLocked(bar, prevClose)) return { filled: false, reason: 'UPPER_CIRCUIT' };
  if (order.type === 'BUY_STOP') {
    if (bar.open >= order.trigger) return { filled: true, rawPrice: bar.open };
    if (bar.high >= order.trigger) return { filled: true, rawPrice: order.trigger };
    return { filled: false, reason: 'NO_TRIGGER' };
  }
  return { filled: true, rawPrice: bar.open };
}

function stepConfig(overrides = {}) {
  const r = config.risk;
  return {
    timeStopDays: r.time_stop_days,
    maxHoldRunner: r.runner_max_hold_days,
    trailAtr: r.runner_trail_atr,
    breakevenBuffer: r.breakeven_buffer_pct / 100,
    ...overrides,
  };
}

function openPosition({ symbol, setup, entryDate, entryPrice, shares, stop, t1, t2, atr, entryCosts, regime }) {
  return {
    symbol, setup, entryDate, entryPrice, initialShares: shares, remaining: shares,
    stop, initialStop: stop, t1, t2, atr, entryCosts, regime,
    riskPerShare: entryPrice - stop,
    t1Hit: false, daysHeld: 0, exitNextOpen: null, closed: false,
    cashIn: 0, sellCosts: 0, legs: [], lastClose: entryPrice,
  };
}

// Advance a position by one bar. Returns raw exit legs [{shares, rawPrice, reason}] (no costs/slippage applied here).
function stepPosition(pos, bar, prevClose, cfg = stepConfig()) {
  const exits = [];
  pos.daysHeld += 1;
  pos.lastClose = bar.close;
  if (isLowerCircuitLocked(bar, prevClose)) return exits;          // cannot sell today

  const exitAll = (rawPrice, reason) => {
    exits.push({ shares: pos.remaining, rawPrice, reason });
    pos.remaining = 0; pos.closed = true;
    return exits;
  };

  if (pos.exitNextOpen) return exitAll(bar.open, pos.exitNextOpen);

  if (bar.low <= pos.stop) {
    const gap = bar.open <= pos.stop;
    const t1Touched = !pos.t1Hit && bar.high >= pos.t1;
    const reason = gap ? 'GAP_THROUGH_STOP' : t1Touched ? 'SAME_BAR_STOP_FIRST' : pos.t1Hit ? 'TRAILING_STOP' : 'STOP_LOSS';
    return exitAll(gap ? bar.open : pos.stop, reason);
  }

  let t1JustHit = false;
  if (!pos.t1Hit && bar.high >= pos.t1) {
    const sell = Math.floor(pos.remaining / 2);
    const raw = bar.open >= pos.t1 ? bar.open : pos.t1;
    if (sell === 0) return exitAll(raw, 'TARGET_1_FULL');
    exits.push({ shares: sell, rawPrice: raw, reason: 'TARGET_1_PARTIAL' });
    pos.remaining -= sell;
    pos.t1Hit = true; t1JustHit = true;
    pos.stop = Math.max(pos.stop, pos.entryPrice * (1 + cfg.breakevenBuffer));
  }

  if (pos.t1Hit && !t1JustHit && bar.high >= pos.t2) {
    return exitAll(bar.open >= pos.t2 ? bar.open : pos.t2, 'TARGET_2_FULL');
  }

  if (pos.t1Hit) {                                                 // ratchet for the NEXT bar
    const trail = bar.close - cfg.trailAtr * pos.atr;
    if (trail > pos.stop) pos.stop = trail;
  }
  if (!pos.t1Hit && pos.daysHeld >= cfg.timeStopDays) pos.exitNextOpen = 'TIME_STOP';
  else if (pos.t1Hit && pos.daysHeld >= cfg.maxHoldRunner) pos.exitNextOpen = 'RUNNER_MAX_HOLD';
  return exits;
}

// Apply slippage + costs to raw exits; returns net cash received. Mutates pos.
function settleExits(pos, exits, date) {
  let cash = 0;
  for (const e of exits) {
    const fill = slip(e.rawPrice, 'SELL');
    const value = e.shares * fill;
    const costs = calcCosts(value, 'SELL');
    cash += value - costs;
    pos.cashIn += value - costs;
    pos.sellCosts += costs;
    pos.legs.push({ date, shares: e.shares, price: r2(fill), reason: e.reason });
  }
  return cash;
}

function summarizeTrade(pos, exitDate) {
  const invested = pos.initialShares * pos.entryPrice + pos.entryCosts;
  const pnl = pos.cashIn - invested;
  const riskCash = pos.initialShares * pos.riskPerShare;
  return {
    symbol: pos.symbol, setup: pos.setup, regime: pos.regime,
    entryDate: pos.entryDate, exitDate,
    entryPrice: r2(pos.entryPrice), shares: pos.initialShares,
    pnl: Math.round(pnl), pnlPct: r2((pnl / invested) * 100),
    rMultiple: riskCash > 0 ? r2(pnl / riskCash) : 0,       // net of ALL costs + slippage
    reason: pos.legs.length ? pos.legs[pos.legs.length - 1].reason : 'UNKNOWN',
    daysHeld: pos.daysHeld,
    friction: Math.round(pos.entryCosts + pos.sellCosts),
    legs: pos.legs,
  };
}

// Single-signal simulation (no portfolio) — used by the forward-signal resolver and tests.
// signal: { setup, orderType, trigger, stop, t1, t2, atr }; bars sorted ascending; signalIdx = index of signal day.
function simulateSignal(bars, signalIdx, signal, { refCapital = 500000, regimeMult = 1 } = {}) {
  const fillIdx = signalIdx + 1;
  if (fillIdx >= bars.length) return { status: 'PENDING_ENTRY' };
  const prevClose = bars[signalIdx].close;
  const fill = resolveEntryFill(bars[fillIdx], prevClose, { type: signal.orderType, trigger: signal.trigger });
  if (!fill.filled) return { status: 'NO_FILL', reason: fill.reason };

  const entryPrice = slip(fill.rawPrice, 'BUY');
  const risk = entryPrice - signal.stop;
  if (risk <= 0 || entryPrice >= signal.t1) return { status: 'NO_FILL', reason: 'INVALID_AFTER_GAP' };
  const rr = (signal.t1 - entryPrice) / risk;
  if (rr < config.risk.min_rr_t1) return { status: 'NO_FILL', reason: 'RR_DEGRADED' };

  const shares = Math.max(1, Math.floor((refCapital * (config.risk.max_risk_pct_per_trade / 100) * regimeMult) / risk));
  const entryCosts = calcCosts(shares * entryPrice, 'BUY');
  const pos = openPosition({ symbol: signal.symbol, setup: signal.setup, entryDate: bars[fillIdx].date, entryPrice, shares,
    stop: signal.stop, t1: signal.t1, t2: signal.t2, atr: signal.atr, entryCosts });
  const cfg = stepConfig();
  for (let i = fillIdx; i < bars.length; i++) {
    const exits = stepPosition(pos, bars[i], bars[i - 1].close, cfg);
    settleExits(pos, exits, bars[i].date);
    if (pos.closed) return { status: 'CLOSED', trade: summarizeTrade(pos, bars[i].date) };
  }
  return { status: 'OPEN', position: pos };
}

module.exports = {
  calcCosts, slip, isUpperCircuitLocked, isLowerCircuitLocked, resolveEntryFill,
  stepConfig, openPosition, stepPosition, settleExits, summarizeTrade, simulateSignal, r2,
};
