// Analysis routes — full expert pipeline analysis
const express = require('express');
const router = express.Router();
const { aggregateStockData } = require('../services/dataAggregator.cjs');
const { initializeAI, isInitialized, runExpertPipeline, setModels } = require('../services/aiEngine.cjs');
const { getMarketNews } = require('../services/newsService.cjs');
const cache = require('../utils/cache.cjs');

// Initialize AI with API key
const SYMBOL_RE = /^[A-Za-z0-9&.^-]{1,20}$/;
const badSymbol = (sym) => typeof sym !== 'string' || !SYMBOL_RE.test(sym.trim());

router.post('/init', (req, res) => {
  try {
    // A server-wide singleton key must not be overwritable by any caller. Set GEMINI_API_KEY / OPENROUTER_API_KEY in .env instead.
    if (process.env.ALLOW_RUNTIME_API_KEY !== 'true') {
      return res.status(403).json({ error: 'Runtime API-key changes are disabled. Set the key in .env (or ALLOW_RUNTIME_API_KEY=true for local use only).' });
    }
    const { apiKey, useProModel } = req.body;
    if (!apiKey) {
      return res.status(400).json({ error: 'An OpenRouter or Google Gemini API key is required' });
    }
    initializeAI(apiKey);
    if (useProModel !== undefined) {
      setModels(useProModel);
    }
    res.json({ success: true, message: 'AI engine initialized successfully' });
  } catch (err) {
    console.error('[Route] Init error:', err.message);
    res.status(500).json({ error: err.message });
  }
});

// Check if AI is initialized
router.get('/status', (req, res) => {
  res.json({ initialized: isInitialized() });
});

// Fetch market data with instant expert synthesis (stage 1)
router.post('/data', async (req, res) => {
  try {
    const { symbol, newsApiKey } = req.body;
    if (!symbol) return res.status(400).json({ error: 'Stock symbol is required' });
    if (badSymbol(symbol)) return res.status(400).json({ error: 'Invalid stock symbol' });
    
    console.log(`[Analysis] Fetching market data for ${symbol}...`);
    const stockData = await aggregateStockData(symbol, { newsApiKey });
    const expertAnalysis = await runExpertPipeline(stockData);
    
    res.json({
      symbol: symbol.toUpperCase(),
      quote: stockData.quote,
      marketRegime: stockData.marketRegime,
      relativeStrength: stockData.relativeStrength,
      technicals: stockData.technicals,
      swingPlaybook: stockData.swingPlaybook,
      quantConsensus: stockData.quantConsensus,
      profitMaximizer: stockData.profitMaximizer,
      news: stockData.news,
      reddit: stockData.reddit,
      chartData: stockData.chartData,
      expertAnalysis,
    });
  } catch (err) {
    console.error('[Route] Data error:', err.message);
    res.status(500).json({ error: err.message || 'Data fetch failed' });
  }
});

// Run full analysis on a stock (stage 2 / live re-eval)
router.post('/analyze', async (req, res) => {
  try {
    const { symbol, newsApiKey } = req.body;
    if (!symbol) {
      return res.status(400).json({ error: 'Stock symbol is required' });
    }
    if (badSymbol(symbol)) return res.status(400).json({ error: 'Invalid stock symbol' });

    // Check cache for full analysis
    const cacheKey = `fullAnalysis:${symbol.toUpperCase()}`;
    const cached = cache.get(cacheKey);
    if (cached) {
      console.log(`[Analysis] Serving cached analysis for ${symbol}`);
      return res.json(cached);
    }

    console.log(`[Analysis] Starting analysis for ${symbol}...`);
    
    // Step 1: Ensure data is aggregated
    const stockData = await aggregateStockData(symbol, { newsApiKey });

    // Step 2: Run through expert pipeline (uses AI if key set, else high-accuracy deterministic synthesis)
    const expertAnalysis = await runExpertPipeline(stockData);

    // NOTE: signals are NOT logged from user clicks any more. That created selection bias (only stocks you looked at),
    // used intraday prices, and polluted the forward test. Signals are logged by `npm run eod-scan` after the close.
    const signalAudit = null;

    const result = {
      symbol: symbol.toUpperCase(),
      analyzedAt: new Date().toISOString(),
      quote: stockData.quote,
      marketRegime: stockData.marketRegime,
      relativeStrength: stockData.relativeStrength,
      technicals: stockData.technicals,
      swingPlaybook: stockData.swingPlaybook,
      quantConsensus: stockData.quantConsensus,
      profitMaximizer: stockData.profitMaximizer,
      signalAudit,
      news: stockData.news,
      reddit: stockData.reddit,
      chartData: stockData.chartData,
      expertAnalysis,
    };

    cache.set(cacheKey, result, 1800); // 30-min cache
    res.json(result);
  } catch (err) {
    console.error('[Route] Analysis error:', err.message);
    res.status(500).json({ error: err.message || 'Analysis failed' });
  }
});

// Get market news
router.get('/market-news', async (req, res) => {
  try {
    const news = await getMarketNews();
    res.json({ news });
  } catch (err) {
    console.error('[Route] Market news error:', err.message);
    res.status(500).json({ error: 'Failed to fetch market news' });
  }
});

// Public Tamper-Proof Signal Audit Log (Tier 3 Institutional Verification)
router.get('/signals-audit', (req, res) => {
  try {
    const { getPublicAuditLog } = require('../db/signalLogger.cjs');
    const limit = parseInt(req.query.limit) || 100;
    const audit = getPublicAuditLog(limit);
    res.json(audit);
  } catch (err) {
    console.error('[Route] Signals audit error:', err.message);
    res.status(500).json({ error: 'Failed to fetch public audit log' });
  }
});

// Verify cryptographic SHA-256 fingerprint of any signal
router.get('/verify-signal/:uuid', (req, res) => {
  try {
    const { verifySignalIntegrity } = require('../db/signalLogger.cjs');
    const verification = verifySignalIntegrity(req.params.uuid);
    res.json(verification);
  } catch (err) {
    console.error('[Route] Verify signal error:', err.message);
    res.status(500).json({ error: 'Failed to verify signal' });
  }
});

module.exports = router;
