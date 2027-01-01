// Stock routes — search, quotes, historical data
const express = require('express');
const router = express.Router();
const yahooFinance = require('../services/yahooFinance.cjs');
const { scanSwingUniverse } = require('../services/screener.cjs');

// Search stocks
router.get('/search', async (req, res) => {
  try {
    const { q } = req.query;
    if (!q || q.length < 1) {
      return res.status(400).json({ error: 'Search query is required' });
    }
    const results = await yahooFinance.searchStocks(q);
    res.json({ results });
  } catch (err) {
    console.error('[Route] Search error:', err.message);
    res.status(500).json({ error: 'Failed to search stocks' });
  }
});

// Get stock quote
router.get('/quote/:symbol', async (req, res) => {
  try {
    const { symbol } = req.params;
    const quote = await yahooFinance.getQuote(symbol);
    res.json({ quote });
  } catch (err) {
    console.error('[Route] Quote error:', err.message);
    res.status(500).json({ error: `Failed to fetch quote for ${req.params.symbol}` });
  }
});

// Get historical data
router.get('/historical/:symbol', async (req, res) => {
  try {
    const { symbol } = req.params;
    const { range = '6mo', interval = '1d' } = req.query;
    const data = await yahooFinance.getHistorical(symbol, range, interval);
    res.json({ data });
  } catch (err) {
    console.error('[Route] Historical error:', err.message);
    res.status(500).json({ error: `Failed to fetch historical data for ${req.params.symbol}` });
  }
});

router.get('/scan', async (req, res) => {
  try {
    const tier = req.query.tier || 'PRO';
    const scan = await scanSwingUniverse(tier);
    res.json(scan);
  } catch (err) {
    console.error('[Route] Scan error:', err.message);
    res.status(500).json({ error: 'Failed to scan swing universe' });
  }
});

// Morning Breakout & Coiled Spring Live Trigger Radar
const { getMorningBreakoutTriggers } = require('../services/morningTriggerEngine.cjs');
router.get('/morning-triggers', async (req, res) => {
  try {
    const tier = req.query.tier || 'PRO';
    const data = await getMorningBreakoutTriggers(tier);
    res.json(data);
  } catch (err) {
    console.error('[Route] Morning triggers error:', err.message);
    res.status(500).json({ error: 'Failed to fetch morning breakout triggers' });
  }
});

// Get current market regime
const { getMarketRegime } = require('../services/regimeEngine.cjs');
router.get('/regime', async (req, res) => {
  try {
    const regime = await getMarketRegime();
    res.json(regime);
  } catch (err) {
    console.error('[Route] Regime error:', err.message);
    res.status(500).json({ error: 'Failed to fetch market regime' });
  }
});

// Serve the LAST saved backtest report (written by `npm run backtest`). Never runs a simulation inside a web request
// and never fabricates numbers: if no real report exists, the card simply has nothing to show.
const fs = require('fs');
const path = require('path');
router.get('/backtest', (req, res) => {
  const f = path.join(__dirname, '../../data/backtest_report.json');
  if (!fs.existsSync(f)) return res.status(404).json({ error: 'No backtest report yet. Run: npm run backtest' });
  try {
    const r = JSON.parse(fs.readFileSync(f, 'utf8'));
    const S = r.strategy;
    res.json({
      winRate: S.winRatePct, profitFactor: S.profitFactor, maxDrawdownPct: S.maxDrawdownPct, totalTrades: S.trades,
      netReturnPct: S.netReturnPct, niftyReturnPct: r.nifty.returnPct, expectancyR: S.expectancyR, outOfSample: S.outOfSample,
      generatedAt: r.generatedAt, dataSource: r.dataSource, synthetic: r.synthetic, passed: r.passed, checks: r.checks,
    });
  } catch (err) {
    res.status(500).json({ error: 'Backtest report unreadable' });
  }
});

module.exports = router;
