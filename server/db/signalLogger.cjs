// Immutable Live Signal Logger — StockSage India Quant V3.1
// Provides a tamper-proof forward signal registry with SHA-256 cryptographic verification.
// Signals are recorded at EOD before market opens and resolved forward using realistic execution.

const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const Database = require('better-sqlite3');

const dbPath = path.join(__dirname, '../../data/stocksage_v2.db');
const chainPath = path.join(__dirname, '../../data/signals_chain.ndjson');
fs.mkdirSync(path.dirname(dbPath), { recursive: true });
const db = new Database(dbPath);

// Ensure immutable table exists
db.exec(`
  CREATE TABLE IF NOT EXISTS signals_immutable_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    signal_uuid TEXT UNIQUE NOT NULL,
    created_at TEXT NOT NULL,
    signal_date TEXT NOT NULL,
    symbol TEXT NOT NULL,
    setup TEXT NOT NULL,
    score INTEGER NOT NULL,
    entry_price REAL NOT NULL,
    stop_loss REAL NOT NULL,
    target1 REAL NOT NULL,
    target2 REAL NOT NULL,
    atr REAL NOT NULL,
    market_regime TEXT NOT NULL,
    state_hash TEXT NOT NULL,
    resolution_status TEXT DEFAULT 'PENDING',
    resolution_date TEXT,
    resolution_price REAL,
    realized_pnl_pct REAL,
    realized_r_multiple REAL,
    resolution_reason TEXT
  );
  CREATE INDEX IF NOT EXISTS idx_signals_sym_date ON signals_immutable_log(symbol, signal_date);
  CREATE INDEX IF NOT EXISTS idx_signals_status ON signals_immutable_log(resolution_status);
`);
// migrations: order semantics + provenance
for (const col of ["order_type TEXT DEFAULT 'MARKET'", 'trigger_price REAL', "source TEXT DEFAULT 'EOD_SCAN'"]) {
  try { db.exec(`ALTER TABLE signals_immutable_log ADD COLUMN ${col}`); } catch (_) { /* already there */ }
}

// ── Hash chain, stored in a plain file OUTSIDE the database. Commit this file to git (or publish its head hash)
// after every scan: anyone can then detect edits/deletions of past signals, because each entry hashes the previous one.
function readChain() {
  if (!fs.existsSync(chainPath)) return [];
  return fs.readFileSync(chainPath, 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
}
function appendChain(entry) {
  const chain = readChain();
  const prev = chain.length ? chain[chain.length - 1].chainHash : 'GENESIS';
  const chainHash = crypto.createHash('sha256').update(`${prev}|${entry.uuid}|${entry.stateHash}`).digest('hex');
  fs.appendFileSync(chainPath, JSON.stringify({ ...entry, prev, chainHash }) + '\n');
  return chainHash;
}
function verifyChain() {
  const chain = readChain();
  let prev = 'GENESIS';
  for (let i = 0; i < chain.length; i++) {
    const e = chain[i];
    const h = crypto.createHash('sha256').update(`${prev}|${e.uuid}|${e.stateHash}`).digest('hex');
    if (e.prev !== prev || e.chainHash !== h) return { valid: false, brokenAt: i, entries: chain.length };
    prev = h;
  }
  return { valid: true, entries: chain.length, head: prev };
}

// Compute SHA-256 fingerprint for tamper detection
function computeSignalHash(data) {
  const payload = [
    data.symbol.toUpperCase(),
    data.signalDate,
    data.setup || '',
    data.orderType || 'MARKET',
    Number(data.triggerPrice ?? data.entryPrice).toFixed(2),
    Number(data.stopLoss).toFixed(2),
    Number(data.target1).toFixed(2),
    Number(data.target2 ?? 0).toFixed(2),
    Number(data.score),
    data.marketRegime || 'NEUTRAL'
  ].join('|');

  return crypto.createHash('sha256').update(payload).digest('hex');
}

// Log a new immutable forward signal (Cannot be modified post-creation)
function logSignal(signalData) {
  const {
    symbol,
    signalDate = new Date().toISOString().split('T')[0],
    setup = 'BREAKOUT',
    score = 70,
    entryPrice,
    stopLoss,
    target1,
    target2 = target1 * 1.05,
    atr = entryPrice * 0.02,
    marketRegime = 'NEUTRAL',
    orderType = 'MARKET',
    triggerPrice = entryPrice,
    source = 'EOD_SCAN'
  } = signalData;

  if (!symbol || !entryPrice || !stopLoss || !target1) {
    throw new Error('Missing required price levels for immutable signal logging');
  }

  // Check if signal already recorded
  const existing = db.prepare(`SELECT * FROM signals_immutable_log WHERE symbol = ? AND signal_date = ?`).get(symbol.toUpperCase(), signalDate);
  if (existing) {
    return { logged: false, reason: 'ALREADY_EXISTS', signal: existing };
  }

  const signalUuid = crypto.randomUUID();
  const createdAt = new Date().toISOString();
  const stateHash = computeSignalHash({
    symbol, signalDate, setup, orderType, triggerPrice, entryPrice, stopLoss, target1, target2, score, marketRegime
  });

  const stmt = db.prepare(`
    INSERT INTO signals_immutable_log (
      signal_uuid, created_at, signal_date, symbol, setup, score,
      entry_price, stop_loss, target1, target2, atr, market_regime,
      state_hash, resolution_status, order_type, trigger_price, source
    ) VALUES (
      ?, ?, ?, ?, ?, ?,
      ?, ?, ?, ?, ?, ?,
      ?, 'PENDING', ?, ?, ?
    )
  `);

  stmt.run(
    signalUuid, createdAt, signalDate, symbol.toUpperCase(), setup, Math.round(score),
    Math.round(entryPrice * 100) / 100, Math.round(stopLoss * 100) / 100,
    Math.round(target1 * 100) / 100, Math.round(target2 * 100) / 100,
    Math.round(atr * 100) / 100, marketRegime, stateHash, orderType, Math.round(triggerPrice * 100) / 100, source
  );
  const chainHash = appendChain({ uuid: signalUuid, symbol: symbol.toUpperCase(), signalDate, createdAt, stateHash });

  return {
    logged: true,
    signalUuid,
    createdAt,
    stateHash,
    chainHash,
    symbol: symbol.toUpperCase(),
    signalDate
  };
}

// Verify integrity of a logged signal by recomputing hash
function verifySignalIntegrity(signalUuid) {
  const row = db.prepare(`SELECT * FROM signals_immutable_log WHERE signal_uuid = ?`).get(signalUuid);
  if (!row) return { valid: false, error: 'SIGNAL_NOT_FOUND' };

  const recomputed = computeSignalHash({
    symbol: row.symbol,
    signalDate: row.signal_date,
    setup: row.setup,
    orderType: row.order_type || 'MARKET',
    triggerPrice: row.trigger_price ?? row.entry_price,
    entryPrice: row.entry_price,
    stopLoss: row.stop_loss,
    target1: row.target1,
    target2: row.target2,
    score: row.score,
    marketRegime: row.market_regime
  });

  const isTamperFree = recomputed === row.state_hash;
  return {
    valid: isTamperFree,
    signalUuid: row.signal_uuid,
    recordedHash: row.state_hash,
    computedHash: recomputed,
    isTamperFree
  };
}

// Pending signals for the resolver (never filled / still open)
function getPendingSignals() {
  return db.prepare(`SELECT * FROM signals_immutable_log WHERE resolution_status = 'PENDING' ORDER BY signal_date`).all();
}

// Resolution fields are the ONLY mutable columns; signal fields are covered by the hash + external chain.
function applyResolution(uuid, { status, date, price, pnlPct, rMultiple, reason }) {
  db.prepare(`UPDATE signals_immutable_log SET resolution_status = ?, resolution_date = ?, resolution_price = ?,
    realized_pnl_pct = ?, realized_r_multiple = ?, resolution_reason = ? WHERE signal_uuid = ? AND resolution_status = 'PENDING'`)
    .run(status, date, price ?? null, pnlPct ?? null, rMultiple ?? null, reason ?? null, uuid);
}

// Retrieve public forward audit trail. Stats cover ALL closed signals (not just the latest page) and exclude no-fills.
function getPublicAuditLog(limit = 100) {
  const rows = db.prepare(`SELECT * FROM signals_immutable_log ORDER BY created_at DESC LIMIT ?`).all(limit);
  const closed = db.prepare(`SELECT realized_pnl_pct, realized_r_multiple FROM signals_immutable_log WHERE resolution_status = 'CLOSED'`).all();
  const total = db.prepare(`SELECT COUNT(*) c FROM signals_immutable_log`).get().c;
  const noFill = db.prepare(`SELECT COUNT(*) c FROM signals_immutable_log WHERE resolution_status = 'NO_FILL'`).get().c;
  const wins = closed.filter(r => (r.realized_pnl_pct || 0) > 0).length;
  const avgR = closed.length ? closed.reduce((a, r) => a + (r.realized_r_multiple || 0), 0) / closed.length : 0;

  return {
    totalSignals: total,
    closedCount: closed.length,
    noFillCount: noFill,
    openOrPendingCount: total - closed.length - noFill,
    liveWinRate: closed.length ? Math.round((wins / closed.length) * 10000) / 100 : null,
    liveAvgRMultiple: closed.length ? Math.round(avgR * 100) / 100 : null,
    sampleSizeWarning: closed.length < 100 ? `Only ${closed.length} closed signals — far too few to conclude anything (aim for 100+).` : null,
    chain: verifyChain(),
    signals: rows.map(r => ({
      uuid: r.signal_uuid, date: r.signal_date, createdAt: r.created_at, symbol: r.symbol, setup: r.setup, score: r.score,
      orderType: r.order_type, trigger: r.trigger_price, stop: r.stop_loss, target1: r.target1, target2: r.target2,
      regime: r.market_regime, source: r.source, hash: r.state_hash.substring(0, 16) + '...',
      status: r.resolution_status, resolutionDate: r.resolution_date, resolutionPrice: r.resolution_price,
      pnlPct: r.realized_pnl_pct, rMultiple: r.realized_r_multiple, reason: r.resolution_reason
    }))
  };
}

module.exports = {
  logSignal,
  getPendingSignals,
  applyResolution,
  verifyChain,
  verifySignalIntegrity,
  getPublicAuditLog,
  computeSignalHash
};
