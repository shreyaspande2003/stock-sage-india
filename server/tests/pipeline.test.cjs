const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs'); const path = require('path');
const { makeNiftyContext, evaluateSignal, buildRegimeSeries } = require('../services/signalPipeline.cjs');

const dir = path.join(__dirname, '../../data/test_fixture');
if (!fs.existsSync(path.join(dir, '_NSEI.json'))) {   // causality tests only need *some* price series; generate the random-walk fixture on demand
  require('child_process').execFileSync(process.execPath, [path.join(__dirname, '../backtest/makeTestFixture.cjs'), dir, '22'], { stdio: 'ignore' });
}
const have = true;
const load = (s) => JSON.parse(fs.readFileSync(path.join(dir, s + '.json'), 'utf8')).bars;

test('regime at date T is identical whether or not future NIFTY bars exist', { skip: !have && 'run: node server/backtest/makeTestFixture.cjs' }, () => {
  const n = load('_NSEI');
  for (const cut of [400, 700, 1000, 1300]) {
    const full = buildRegimeSeries(n), part = buildRegimeSeries(n.slice(0, cut + 1));
    assert.deepEqual(full.get(n[cut].date), part.get(n[cut].date));
  }
});

test('signal at T ignores everything after T (stock AND nifty)', { skip: !have && 'run: node server/backtest/makeTestFixture.cjs' }, () => {
  const stock = load('RELIANCE'), n = load('_NSEI');
  let compared = 0;
  for (let t = 300; t < stock.length - 1; t += 37) {
    const a = evaluateSignal(stock.slice(0, t + 1), { niftyCtx: makeNiftyContext(n), regime: 'RISK_ON', minScore: 0 });
    const nPoison = n.map((b, i) => (i > t ? { ...b, close: b.close * 3, open: b.open * 3, high: b.high * 3, low: b.low * 3 } : b));
    const b = evaluateSignal(stock.slice(0, t + 1), { niftyCtx: makeNiftyContext(nPoison), regime: 'RISK_ON', minScore: 0 });
    assert.deepEqual(a, b); compared++;
  }
  assert.ok(compared > 10);
});
