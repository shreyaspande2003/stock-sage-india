const test = require('node:test');
const assert = require('node:assert/strict');
const T = require('../services/tradeEngine.cjs');

const bar = (date, o, h, l, c, v = 1e6) => ({ date, open: o, high: h, low: l, close: c, volume: v });
const mk = (over = {}) => T.openPosition({ symbol: 'X', setup: 'T', entryDate: 'd0', entryPrice: 100, shares: 100, stop: 95, t1: 110, t2: 120, atr: 3, entryCosts: 0, ...over });

test('delivery STT is charged on BOTH buy and sell', () => {
  const buy = T.calcCosts(100000, 'BUY'), sell = T.calcCosts(100000, 'SELL');
  assert.ok(buy >= 100, `buy side must include 0.1% STT, got ${buy}`);
  assert.ok(sell >= 100 + 15.93);
});

test('gap-through-stop fills at the OPEN, not the stop', () => {
  const p = mk(); const ex = T.stepPosition(p, bar('d1', 90, 92, 88, 91), 100);
  assert.equal(ex[0].rawPrice, 90); assert.equal(ex[0].reason, 'GAP_THROUGH_STOP'); assert.ok(p.closed);
});

test('same bar touches stop and T1 => stop wins', () => {
  const p = mk(); const ex = T.stepPosition(p, bar('d1', 100, 111, 94, 105), 100);
  assert.equal(ex[0].reason, 'SAME_BAR_STOP_FIRST'); assert.equal(ex[0].rawPrice, 95);
});

test('T1 sells half, moves stop to breakeven+, and cannot also hit T2 on the same bar', () => {
  const p = mk(); const ex = T.stepPosition(p, bar('d1', 101, 125, 99, 120), 100);
  assert.equal(ex.length, 1); assert.equal(ex[0].reason, 'TARGET_1_PARTIAL'); assert.equal(ex[0].shares, 50);
  assert.ok(p.stop >= 100.5 && !p.closed);
});

test('runner is stopped at breakeven stop on a later bar', () => {
  const p = mk(); T.stepPosition(p, bar('d1', 101, 111, 99.9, 108), 100);
  const ex = T.stepPosition(p, bar('d2', 106, 107, 99, 100), 108);
  assert.equal(ex[0].reason, 'TRAILING_STOP'); assert.ok(p.closed);
});

test('time stop exits at the NEXT open, not the trigger-day close', () => {
  const p = mk(); const cfg = T.stepConfig({ timeStopDays: 2 });
  assert.equal(T.stepPosition(p, bar('d1', 100, 102, 99, 101), 100, cfg).length, 0);
  assert.equal(T.stepPosition(p, bar('d2', 101, 103, 100, 102), 101, cfg).length, 0);
  assert.equal(p.exitNextOpen, 'TIME_STOP');
  const ex = T.stepPosition(p, bar('d3', 104, 105, 103, 104), 102, cfg);
  assert.equal(ex[0].rawPrice, 104);
});

test('upper-circuit locked entry is unfillable (regression: old code compared a number with a date string => NaN)', () => {
  const locked = bar('d1', 105, 105, 105, 105);
  assert.equal(T.resolveEntryFill(locked, 100, { type: 'MARKET' }).filled, false);
  assert.equal(T.resolveEntryFill(locked, 100, { type: 'MARKET' }).reason, 'UPPER_CIRCUIT');
});

test('lower-circuit locked bar defers the exit', () => {
  const p = mk(); const ex = T.stepPosition(p, bar('d1', 94, 94, 94, 94), 100);
  assert.equal(ex.length, 0); assert.ok(!p.closed);
});

test('buy-stop: gap above trigger fills at open; intrabar trigger fills at trigger; untouched => no fill', () => {
  const o = { type: 'BUY_STOP', trigger: 100 };
  assert.equal(T.resolveEntryFill(bar('d', 103, 105, 102, 104), 99, o).rawPrice, 103);
  assert.equal(T.resolveEntryFill(bar('d', 98, 101, 97, 100), 99, o).rawPrice, 100);
  assert.equal(T.resolveEntryFill(bar('d', 96, 98, 95, 97), 99, o).filled, false);
});

test('trade R-multiple is net of costs and slippage and counts the whole position once', () => {
  const bars = [bar('s', 99, 100, 98, 100), bar('e', 100, 101, 99.5, 100.5), bar('x', 100, 112, 100, 111), bar('y', 111, 125, 110, 124)];
  const r = T.simulateSignal(bars, 0, { symbol: 'X', setup: 'T', orderType: 'MARKET', trigger: 100, stop: 95, t1: 110, t2: 120, atr: 3 });
  assert.equal(r.status, 'CLOSED');
  assert.equal(r.trade.legs.length, 2);
  assert.ok(r.trade.rMultiple > 0 && r.trade.rMultiple < 3.5);
  const gross = (110 - 100) * 0.5 + (120 - 100) * 0.5;      // 15 per share before costs
  assert.ok(r.trade.pnl < gross * r.trade.shares, 'net pnl must be below gross pnl');
});
