// StockSage 3 Express BFF routes (/api/v3/*) with strict §18.1 auth & upload validation.
const crypto = require('crypto');
const express = require('express');
const multer = require('multer');
const { callPythonV3 } = require('../services/v3Bridge.cjs');
const { liveStockDetail, liveImportHoldings } = require('../services/v3LiveFallback.cjs');
const { parsePortfolioStatement } = require('../services/statementParser.cjs');

const router = express.Router();
const uploadStatement = multer({
  storage: multer.memoryStorage(),
  limits: { fileSize: 5 * 1024 * 1024 },
  fileFilter: (_req, file, cb) => {
    const ok = /\.(csv|xlsx|xls|pdf)$/i.test(file.originalname || '')
      || ['text/csv', 'application/pdf', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'application/vnd.ms-excel'].includes(file.mimetype);
    cb(ok ? null : new Error('Only .pdf, .xlsx, .xls, or .csv statement files are accepted'), ok);
  },
});

function timingSafeMatch(expected, actual) {
  const a = Buffer.from(String(expected || ''), 'utf8');
  const b = Buffer.from(String(actual || ''), 'utf8');
  if (a.length === 0 || a.length !== b.length) return false;
  return crypto.timingSafeEqual(a, b);
}

function extractToken(req) {
  const auth = String(req.headers.authorization || '');
  if (auth.toLowerCase().startsWith('bearer ')) return auth.slice(7).trim();
  return String(req.headers['x-stocksage-token'] || '').trim();
}

function isHostedProd() {
  return Boolean(process.env.RENDER) && process.env.NODE_ENV === 'production';
}

function requireOperatorAuth(req, res, next) {
  const configuredToken = process.env.STOCKSAGE_OPERATOR_TOKEN || '';
  if (!configuredToken) {
    // Hosted deployments without a configured operator token fail closed on private routes/mutations (§18.1).
    if (isHostedProd()) {
      return res.status(401).json({ error: 'Private operator token required in hosted production.' });
    }
    return next();
  }
  const provided = extractToken(req);
  if (!timingSafeMatch(configuredToken, provided)) {
    return res.status(401).json({ error: 'Invalid or missing operator authorization token.' });
  }
  return next();
}

router.get('/system/auth-status', (req, res) => {
  const configuredToken = process.env.STOCKSAGE_OPERATOR_TOKEN || '';
  const authRequired = Boolean(configuredToken) || isHostedProd();
  const authenticated = configuredToken ? timingSafeMatch(configuredToken, extractToken(req)) : !isHostedProd();
  res.json({
    auth_required: authRequired,
    authenticated,
    hosted: isHostedProd(),
    ai_env_configured: Boolean(process.env.OPENROUTER_API_KEY || process.env.GEMINI_API_KEY),
    telegram_env_configured: Boolean(process.env.TELEGRAM_BOT_TOKEN && process.env.TELEGRAM_CHAT_ID),
  });
});

router.get('/overview', async (_req, res) => {
  res.json(await callPythonV3('overview'));
});

router.get('/market/regime', async (_req, res) => {
  res.json(await callPythonV3('regime'));
});

router.get('/discover', async (req, res) => {
  const args = {
    search: String(req.query.search || '').slice(0, 40),
    eligible_only: req.query.eligible_only !== 'false',
    flag_filter: String(req.query.flag || '').slice(0, 40),
    sort_by: String(req.query.sort_by || 'rank'),
    sort_dir: String(req.query.sort_dir || 'asc'),
    page: Math.max(1, parseInt(String(req.query.page || '1'), 10) || 1),
    page_size: Math.min(200, Math.max(5, parseInt(String(req.query.page_size || '50'), 10) || 50)),
  };
  res.json(await callPythonV3('discover', args));
});

router.get('/discover.csv', async (req, res) => {
  const data = await callPythonV3('discover', {
    search: String(req.query.search || '').slice(0, 40),
    eligible_only: req.query.eligible_only !== 'false',
    flag_filter: String(req.query.flag || '').slice(0, 40),
    sort_by: String(req.query.sort_by || 'rank'),
    sort_dir: String(req.query.sort_dir || 'asc'),
    page: 1,
    page_size: 500,
  });
  const cols = ['rank', 'symbol', 'close', 'r6_pct', 'r12_pct', 'vol_pct', 'score', 'median_val_cr', 'flags', 'eligible', 'reasons'];
  const escapeCell = (v) => `"${String(v ?? '').replace(/"/g, '""')}"`;
  const lines = [cols.join(',')];
  for (const row of data.payload?.items || []) {
    lines.push(cols.map((c) => escapeCell(row[c])).join(','));
  }
  res.setHeader('Content-Type', 'text/csv; charset=utf-8');
  res.setHeader('Content-Disposition', 'attachment; filename="stocksage_discover.csv"');
  res.send(lines.join('\n'));
});

router.get('/stocks/:symbol/snapshot', async (req, res) => {
  const sym = String(req.params.symbol || '').replace(/[^A-Za-z0-9._&-]/g, '').toUpperCase();
  res.json(await callPythonV3('stock_detail', { symbol: sym }));
});

router.post('/stocks/:symbol/deep-analyze', async (req, res) => {
  const sym = String(req.params.symbol || '').replace(/[^A-Za-z0-9._&-]/g, '').toUpperCase();
  const deep = await liveStockDetail(sym, { deepAi: true }).catch(() => null);
  if (deep) return res.json(deep);
  return res.json(await callPythonV3('stock_detail', { symbol: sym }));
});

router.get('/events/:eventId/study', async (req, res) => {
  const eventId = String(req.params.eventId || '').replace(/[^A-Za-z0-9._-]/g, '');
  res.json(await callPythonV3('event_study', { event_id: eventId }));
});

router.get('/intelligence/feed', async (_req, res) => {
  res.json(await callPythonV3('intelligence'));
});

router.get('/portfolio/summary', requireOperatorAuth, async (req, res) => {
  const mode = req.query.mode === 'swing' ? 'swing' : 'investor';
  res.json(await callPythonV3('portfolio_summary', { mode }));
});

router.post('/portfolio/import', requireOperatorAuth, uploadStatement.single('fills'), async (req, res) => {
  if (!req.file) return res.status(400).json({ error: 'Portfolio statement (.pdf, .xlsx, .xls, or .csv) required.' });
  const ext = (req.file.originalname || '').toLowerCase();
  if (ext.endsWith('.pdf') || ext.endsWith('.xlsx') || ext.endsWith('.xls')) {
    const holdings = await parsePortfolioStatement(req.file.buffer, req.file.originalname);
    if (!holdings || holdings.length === 0) {
      return res.status(400).json({ error: 'Could not extract any valid stock holdings from this statement.' });
    }
    return res.json(liveImportHoldings(holdings));
  }
  const csvText = req.file.buffer.toString('utf8');
  return res.json(await callPythonV3('portfolio_import', { csv_text: csvText }));
});

router.post('/portfolio/scenario', requireOperatorAuth, async (req, res) => {
  const shock = Number(req.body?.market_shock_pct ?? -10);
  if (!Number.isFinite(shock) || shock < -80 || shock > 80) {
    return res.status(400).json({ error: 'market_shock_pct must be between -80 and +80.' });
  }
  return res.json(await callPythonV3('portfolio_scenario', { market_shock_pct: shock }));
});

router.get('/strategies', async (_req, res) => {
  res.json(await callPythonV3('strategies'));
});

router.post('/backtests', requireOperatorAuth, async (req, res) => {
  const nTop = Math.min(50, Math.max(5, parseInt(String(req.body?.n_top ?? '20'), 10) || 20));
  res.json(await callPythonV3('launch_backtest', { n_top: nTop }));
});

router.get('/system/health', requireOperatorAuth, async (_req, res) => {
  res.json(await callPythonV3('system_health'));
});

router.get('/alerts', requireOperatorAuth, async (_req, res) => {
  res.json(await callPythonV3('alerts'));
});

router.post('/alerts/:alertId/state', requireOperatorAuth, async (req, res) => {
  const alertId = String(req.params.alertId || '').replace(/[^A-Za-z0-9_-]/g, '');
  const state = String(req.body?.state || '').toUpperCase();
  if (!['UNREAD', 'ACKNOWLEDGED', 'MUTED', 'SNOOZED'].includes(state)) {
    return res.status(400).json({ error: 'Invalid alert state.' });
  }
  return res.json(await callPythonV3('alert_state', { alert_id: alertId, state }));
});

router.get('/research/notes', requireOperatorAuth, async (_req, res) => {
  res.json(await callPythonV3('notes_list'));
});

router.post('/research/notes', requireOperatorAuth, async (req, res) => {
  const title = String(req.body?.title || '').trim().slice(0, 140);
  const body = String(req.body?.body || '').trim().slice(0, 8000);
  const symbol = String(req.body?.symbol || '').replace(/[^A-Za-z0-9._&-]/g, '').toUpperCase();
  const tags = String(req.body?.tags || '').trim().slice(0, 120);
  if (!title || !body) return res.status(400).json({ error: 'Title and body are required.' });
  return res.json(await callPythonV3('note_save', { title, body, symbol, tags }));
});

module.exports = router;
