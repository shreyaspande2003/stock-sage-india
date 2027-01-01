// Integration tests for StockSage 3 Express BFF (/api/v3/*), fail-closed envelopes, CSV export, and §18 operator auth.
process.env.STOCKSAGE_OFFLINE_TEST = '1';
const test = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const express = require('express');
const v3Routes = require('../routes/v3.cjs');
const { parseGrowwPdfText } = require('../services/statementParser.cjs');

function startTestServer() {
  const app = express();
  app.use(express.json({ limit: '1mb' }));
  app.use('/api/v3', v3Routes);
  return new Promise((resolve) => {
    const server = http.createServer(app);
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      resolve({ server, baseUrl: `http://127.0.0.1:${addr.port}` });
    });
  });
}

test('GET /api/v3/overview returns canonical StockSage 3 envelope', async () => {
  const { server, baseUrl } = await startTestServer();
  try {
    const res = await fetch(`${baseUrl}/api/v3/overview`);
    assert.equal(res.status, 200);
    const body = await res.json();
    assert.ok('as_of' in body);
    assert.ok(['EOD', 'LIVE', 'STALE', 'UNAVAILABLE'].includes(body.status));
    assert.ok(body.data_quality && ['PASS', 'EXITS_ONLY', 'NO_TRADE'].includes(body.data_quality.state));
    assert.ok(body.payload && typeof body.payload === 'object');
    assert.ok(body.provenance && typeof body.provenance === 'object');
  } finally {
    await new Promise((r) => server.close(r));
  }
});

test('GET /api/v3/discover and /api/v3/discover.csv return structured results', async () => {
  const { server, baseUrl } = await startTestServer();
  try {
    const res = await fetch(`${baseUrl}/api/v3/discover?page=1&page_size=10`);
    assert.equal(res.status, 200);
    const body = await res.json();
    assert.ok(Array.isArray(body.payload.items));

    const csvRes = await fetch(`${baseUrl}/api/v3/discover.csv`);
    assert.equal(csvRes.status, 200);
    assert.match(csvRes.headers.get('content-type') || '', /text\/csv/);
    const csvText = await csvRes.text();
    assert.ok(csvText.startsWith('rank,symbol,close,r6_pct,r12_pct'));
  } finally {
    await new Promise((r) => server.close(r));
  }
});

test('§18 Operator token protects private routes when STOCKSAGE_OPERATOR_TOKEN is set', async () => {
  const prevToken = process.env.STOCKSAGE_OPERATOR_TOKEN;
  process.env.STOCKSAGE_OPERATOR_TOKEN = 'test-secret-token-123';
  const { server, baseUrl } = await startTestServer();
  try {
    const unauthPortfolio = await fetch(`${baseUrl}/api/v3/portfolio/summary`);
    assert.equal(unauthPortfolio.status, 401);

    const unauthAlerts = await fetch(`${baseUrl}/api/v3/alerts`);
    assert.equal(unauthAlerts.status, 401);

    const unauthBacktest = await fetch(`${baseUrl}/api/v3/backtests`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ n_top: 20 }),
    });
    assert.equal(unauthBacktest.status, 401);

    const authStatusUnauth = await (await fetch(`${baseUrl}/api/v3/system/auth-status`)).json();
    assert.equal(authStatusUnauth.auth_required, true);
    assert.equal(authStatusUnauth.authenticated, false);

    const authHeaders = { Authorization: 'Bearer test-secret-token-123' };
    const authStatusOk = await (
      await fetch(`${baseUrl}/api/v3/system/auth-status`, { headers: authHeaders })
    ).json();
    assert.equal(authStatusOk.authenticated, true);

    const authedPortfolio = await fetch(`${baseUrl}/api/v3/portfolio/summary`, { headers: authHeaders });
    assert.equal(authedPortfolio.status, 200);

    const invalidShock = await fetch(`${baseUrl}/api/v3/portfolio/scenario`, {
      method: 'POST',
      headers: { ...authHeaders, 'Content-Type': 'application/json' },
      body: JSON.stringify({ market_shock_pct: -99 }),
    });
    assert.equal(invalidShock.status, 400);

    const invalidAlertState = await fetch(`${baseUrl}/api/v3/alerts/alert-1/state`, {
      method: 'POST',
      headers: { ...authHeaders, 'Content-Type': 'application/json' },
      body: JSON.stringify({ state: 'INVALID_STATE' }),
    });
    assert.equal(invalidAlertState.status, 400);
  } finally {
    if (prevToken === undefined) {
      delete process.env.STOCKSAGE_OPERATOR_TOKEN;
    } else {
      process.env.STOCKSAGE_OPERATOR_TOKEN = prevToken;
    }
    await new Promise((r) => server.close(r));
  }
});

test('Groww split-page PDF statement parser pairs stocks, ISINs, quantities, and avg prices', () => {
  const sampleText = [
    'Stock Name ISIN Quantity',
    'CUPID LIMITED INE509F01029 120',
    'FEDERAL BANK LTD INE171A01029 3',
    'Average buy price Buy value Closing price Closing value Unrealised P&L',
    '337.69 40522.8 198.15 23778 -16744.8',
    '348.3 1044.9 343.25 1029.75 -15.15',
  ].join('\n');

  const parsed = parseGrowwPdfText(sampleText);
  assert.equal(parsed.length, 2);
  assert.equal(parsed[0].symbol, 'CUPID');
  assert.equal(parsed[0].qty, 120);
  assert.equal(parsed[0].avg_cost, 337.69);
  assert.equal(parsed[1].symbol, 'FEDERALBNK');
  assert.equal(parsed[1].qty, 3);
  assert.equal(parsed[1].avg_cost, 348.3);
});
