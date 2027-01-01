// Express Server — StockSage India Backend
require('dotenv').config();
const express = require('express');
const cors = require('cors');
const path = require('path');

const stockRoutes = require('./routes/stocks.cjs');
const analysisRoutes = require('./routes/analysis.cjs');
const portfolioRoutes = require('./routes/portfolio.cjs');
const v3Routes = require('./routes/v3.cjs');

const app = express();
const PORT = process.env.PORT || 3001;

// ── Security defaults (personal tool: local-only unless you deliberately expose it) ──
const HOST = process.env.HOST || (process.env.RENDER || process.env.NODE_ENV === 'production' ? '0.0.0.0' : '127.0.0.1');
const defaultOrigins = [
  'http://localhost:5173',
  'http://127.0.0.1:5173',
  `http://localhost:${PORT}`,
  `http://127.0.0.1:${PORT}`,
];
if (process.env.RENDER_EXTERNAL_URL) defaultOrigins.push(process.env.RENDER_EXTERNAL_URL);
if (process.env.RENDER) defaultOrigins.push('https://stock-sage-india.onrender.com');
const allowed = (process.env.CORS_ORIGINS || defaultOrigins.join(',')).split(',').map(s => s.trim());
app.disable('x-powered-by');
app.use(cors((req, cb) => {
  const origin = req.headers.origin;
  const host = req.get('host');
  const isSameHost = Boolean(origin && host && (origin === `http://${host}` || origin === `https://${host}`));
  const ok = !origin || isSameHost || allowed.includes(origin);
  cb(ok ? null : new Error('Origin not allowed by CORS'), ok ? { origin: true } : false);
}));
app.use(express.json({ limit: '1mb' }));

// Tiny in-memory per-IP rate limiter (no extra dependency). Analysis endpoints burn LLM tokens, so they get a tighter cap.
function rateLimit({ windowMs, max }) {
  const hits = new Map();
  setInterval(() => { const cut = Date.now() - windowMs; for (const [k, v] of hits) if (v.start < cut) hits.delete(k); }, windowMs).unref();
  return (req, res, next) => {
    const now = Date.now(); const k = req.ip;
    const h = hits.get(k);
    if (!h || now - h.start > windowMs) { hits.set(k, { start: now, n: 1 }); return next(); }
    if (++h.n > max) return res.status(429).json({ error: 'Too many requests, slow down.' });
    next();
  };
}
app.use('/api', rateLimit({ windowMs: 60000, max: 240 }));
app.use('/api/analysis', rateLimit({ windowMs: 60000, max: 20 }));
app.use('/api/portfolio', rateLimit({ windowMs: 60000, max: 60 }));

// API Routes
app.use('/api/stocks', stockRoutes);
app.use('/api/analysis', analysisRoutes);
app.use('/api/portfolio', portfolioRoutes);
app.use('/api/v3', v3Routes);

// Health check
app.get('/api/health', (req, res) => {
  res.json({ status: 'ok', timestamp: new Date().toISOString() });
});

// Serve static files in production
if (process.env.NODE_ENV === 'production') {
  app.use(express.static(path.join(__dirname, '../dist')));
  app.get(/.*/, (req, res) => {
    res.sendFile(path.join(__dirname, '../dist/index.html'));
  });
}

// Error handler: blocked CORS origin => 403, everything else => generic 500 (no stack traces to clients)
app.use((err, req, res, next) => { // eslint-disable-line no-unused-vars
  if (/CORS/.test(err.message)) return res.status(403).json({ error: 'Origin not allowed' });
  console.error('[Server]', err.message);
  res.status(err.status || 500).json({ error: err.status && err.status < 500 ? err.message : 'Internal server error' });
});

app.listen(PORT, HOST, () => {
  console.log(`\n🚀 StockSage India API running on http://${HOST}:${PORT}`);
  console.log(`📊 Ready to analyze Indian stocks!\n`);
});

module.exports = app;
