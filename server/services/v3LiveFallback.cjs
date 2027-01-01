// Live Express/Yahoo Finance + Quant/AI Decision fallback for StockSage 3 (/api/v3/*)
const fs = require('fs');
const path = require('path');
const { parse } = require('csv-parse/sync');
const yahooFinance = require('./yahooFinance.cjs');
const { getMarketRegime } = require('./regimeEngine.cjs');
const { calculateIndicators } = require('./technicalAnalysis.cjs');
const { buildSwingPlaybook } = require('./swingEngine.cjs');
const { calculateRelativeStrength } = require('./rsEngine.cjs');
const { aggregateStockData } = require('./dataAggregator.cjs');
const { generateDeterministicExpertSynthesis, runExpertPipeline, isInitialized } = require('./aiEngine.cjs');
const { calculateQuantConsensus } = require('./quantConsensusEngine.cjs');
const { generateProfitMaximizerPacket } = require('./profitMaximizerEngine.cjs');
const { getMarketNews } = require('./newsService.cjs');
const { UNIVERSE_200, getUniverseByTier } = require('../config/universe200.cjs');
const { mapPool } = require('../utils/pool.cjs');
const cache = require('../utils/cache.cjs');

const HOLDINGS_FILE = path.resolve(__dirname, '../../data/live_holdings.json');

function round(val, digits = 2) {
  if (val == null || Number.isNaN(Number(val))) return null;
  const f = 10 ** digits;
  return Math.round(Number(val) * f) / f;
}

function envelope(asOf, status, payload, checks = [], runId = 'live-express-engine') {
  return {
    as_of: asOf || new Date().toISOString(),
    status,
    data_quality: {
      state: status === 'UNAVAILABLE' ? 'NO_TRADE' : 'PASS',
      checks,
    },
    payload,
    provenance: {
      run_id: runId,
      code_commit: process.env.RENDER_GIT_COMMIT ? String(process.env.RENDER_GIT_COMMIT).slice(0, 8) : 'live',
      config_hash: 'yahoo-quant-ai-v3',
      data_hash: 'live-eod',
    },
  };
}

function calcMomentumFromBars(bars) {
  if (!bars || bars.length < 30) return { r6: null, r12: null, vol: null };
  const last = bars[bars.length - 1].close;
  const idx6m = Math.max(0, bars.length - 126);
  const idx12m = 0;
  const c6 = bars[idx6m]?.close;
  const c12 = bars[idx12m]?.close;
  const r6 = c6 > 0 ? round(((last / c6) - 1) * 100, 2) : null;
  const r12 = c12 > 0 && bars.length >= 200 ? round(((last / c12) - 1) * 100, 2) : r6;

  const rets = [];
  for (let i = 1; i < bars.length; i += 1) {
    if (bars[i - 1].close > 0 && bars[i].close > 0) {
      rets.push(Math.log(bars[i].close / bars[i - 1].close));
    }
  }
  let vol = null;
  if (rets.length > 20) {
    const mean = rets.reduce((a, b) => a + b, 0) / rets.length;
    const variance = rets.reduce((a, r) => a + ((r - mean) ** 2), 0) / (rets.length - 1);
    vol = round(Math.sqrt(variance) * Math.sqrt(252) * 100, 2);
  }
  return { r6, r12, vol };
}

async function getGlobalMacroCues() {
  const cacheKey = 'v3:live:globalCues:v2';
  const cached = cache.get(cacheKey);
  if (cached) return cached;

  const tickers = [
    { key: 'sp500', symbol: '^GSPC', label: 'S&P 500 (US)', unit: '' },
    { key: 'nasdaq', symbol: '^IXIC', label: 'Nasdaq (US)', unit: '' },
    { key: 'brent', symbol: 'BZ=F', label: 'Brent Crude', unit: '$' },
    { key: 'usdinr', symbol: 'USDINR=X', label: 'USD / INR', unit: '₹' },
  ];

  const cues = await Promise.all(
    tickers.map(async (t) => {
      try {
        const q = await yahooFinance.getQuote(t.symbol);
        return {
          key: t.key,
          label: t.label,
          unit: t.unit,
          price: round(q.price, 2),
          change_pct: round(q.changePercent, 2),
        };
      } catch {
        return { key: t.key, label: t.label, unit: t.unit, price: null, change_pct: null };
      }
    }),
  );

  if (cues.some((c) => c.price != null)) {
    cache.set(cacheKey, cues, 600);
  }
  return cues;
}

async function scoreFastSymbol(item, regimeObj) {
  const sym = typeof item === 'string' ? item : item.symbol;
  const sector = (typeof item === 'object' && item.sector) || 'Equities';
  const [quote, hist] = await Promise.all([
    yahooFinance.getQuote(sym),
    yahooFinance.getHistorical(sym, '1y', '1d'),
  ]);
  const rs = await calculateRelativeStrength(hist).catch(() => ({ rsScore: 0.5, rsRating: 50 }));
  const tech = calculateIndicators(hist, { rsScore: rs.rsScore });
  if (tech.v2ScoreData?.components) tech.v2ScoreData.components.rs = rs.rsScore;
  const pb = buildSwingPlaybook(quote, tech, hist, regimeObj?.regime);
  const quant = calculateQuantConsensus(quote, tech, hist, pb, regimeObj || {});
  const mom = calcMomentumFromBars(hist);
  const medVolVal = hist.slice(-20).reduce((s, b) => s + ((b.close || 0) * (b.volume || 0)), 0) / Math.max(1, Math.min(20, hist.length));
  const medCr = round(medVolVal / 1e7, 2);

  const bullPoints = (quant.pillars || []).filter((p) => p.score >= p.maxScore * 0.7).map((p) => p.summary);
  const bearPoints = (quant.pillars || []).filter((p) => p.score < p.maxScore * 0.55).map((p) => p.summary);
  const verdict = quant.overallVerdict || quant.verdict || (pb.tradeWorthy ? 'BUY' : pb.qualityScore < 40 ? 'AVOID' : 'WAIT');

  return {
    symbol: sym,
    name: quote.name || item.name || sym,
    sector,
    close: round(quote.price, 2),
    change_pct: round(quote.changePercent, 2),
    r6_pct: mom.r6,
    r12_pct: mom.r12,
    vol_pct: mom.vol,
    score: round(quant.score ?? pb.qualityScore, 1),
    median_val_cr: medCr ?? 0,
    setup: pb.setup,
    bias: pb.bias,
    verdict,
    trade_worthy: Boolean(pb.tradeWorthy || verdict === 'BUY' || verdict === 'STRONG_BUY'),
    entry: round(quant.executionLevels?.entryPrice ?? pb.levels?.entry, 2),
    stop: round(quant.executionLevels?.stopLoss ?? pb.levels?.stop, 2),
    t1: round(quant.executionLevels?.target1 ?? pb.levels?.t1, 2),
    t2: round(quant.executionLevels?.target2 ?? pb.levels?.t2, 2),
    rr_t1: round(pb.riskRewardT1, 2),
    above_sma200: quote.twoHundredDayAvg ? quote.price > quote.twoHundredDayAvg : null,
    eligible: true,
    flags: pb.tradeWorthy ? `BUY_CANDIDATE ${pb.setup}` : pb.setup || 'WAIT',
    whats_right: bullPoints[0] || (pb.why && pb.why[0]) || 'Holding above key trend support',
    whats_wrong: bearPoints[0] || 'Monitor market regime & stop loss discipline',
    reasons: quant.actionSummary || pb.explain?.howToTrade || 'Live technical scan',
    as_of: hist[hist.length - 1]?.date || new Date().toISOString().slice(0, 10),
  };
}

async function getFastScannedStocks(regimeObj) {
  const cacheKey = 'v3:live:fastScan:v3';
  const cached = cache.get(cacheKey);
  if (cached) return cached;

  const subset = getUniverseByTier('FREE').slice(0, 25);
  const settled = await mapPool(subset, 8, async (item) => {
    try {
      return await scoreFastSymbol(item, regimeObj);
    } catch {
      return null;
    }
  });

  const ranked = settled
    .filter((r) => r && r.close > 0)
    .sort((a, b) => {
      if (a.trade_worthy !== b.trade_worthy) return a.trade_worthy ? -1 : 1;
      return (b.score || 0) - (a.score || 0);
    })
    .map((r, i) => ({ ...r, rank: i + 1 }));

  if (ranked.length > 0) {
    cache.set(cacheKey, ranked, 300);
  }
  return ranked;
}

function readLocalHoldings() {
  try {
    if (!fs.existsSync(HOLDINGS_FILE)) return [];
    const raw = JSON.parse(fs.readFileSync(HOLDINGS_FILE, 'utf8'));
    return Array.isArray(raw) ? raw : [];
  } catch {
    return [];
  }
}

function writeLocalHoldings(rows) {
  fs.mkdirSync(path.dirname(HOLDINGS_FILE), { recursive: true });
  fs.writeFileSync(HOLDINGS_FILE, JSON.stringify(rows, null, 2), 'utf8');
}

function evaluateHoldingAdvice(h, lastClose, pnlPct, quote, mode = 'investor') {
  const sym = String(h.symbol || '').toUpperCase();
  const isEtf = /(ETF|BEES|IETF|GOLD|SILVER)/i.test(sym) || /(ETF|BEES)/i.test(h.name || '');
  const meta = UNIVERSE_200.find((u) => u.symbol === sym);
  const isLargeCap = Boolean((quote?.marketCap && quote.marketCap >= 4e11) || meta?.cap === 'LARGE_CAP');
  const dma50 = quote?.fiftyDayAvg || null;
  const dma200 = quote?.twoHundredDayAvg || null;
  const above50 = dma50 ? lastClose >= dma50 : null;
  const above200 = dma200 ? lastClose >= dma200 : null;

  if (mode === 'swing') {
    if (pnlPct <= -7 || (dma200 && lastClose < dma200 * 0.94 && pnlPct < 0)) {
      return {
        action: 'EXIT / CUT LOSS',
        severity: 'FAILED',
        target_price: round(h.avg_cost, 2),
        stop_price: round(lastClose * 0.96, 2),
        reason: `Swing stop (-7%) triggered (${pnlPct}%). Protect active trading capital.`,
      };
    }
    if (pnlPct >= 20) {
      return {
        action: 'RIDE / TRAIL STOP',
        severity: 'PASS',
        target_price: round(lastClose * 1.15, 2),
        stop_price: round(dma50 || lastClose * 0.93, 2),
        reason: `Up +${pnlPct}%. Trail swing stop at ₹${round(dma50 || lastClose * 0.93, 2)}.`,
      };
    }
    if (pnlPct >= 10) {
      return {
        action: 'BOOK 50% PROFIT',
        severity: 'PASS',
        target_price: round(lastClose * 1.12, 2),
        stop_price: round(h.avg_cost, 2),
        reason: `Up +${pnlPct}%. Book half and move stop to cost ₹${round(h.avg_cost, 2)}.`,
      };
    }
    return {
      action: 'HOLD SWING',
      severity: 'EOD',
      target_price: round(h.avg_cost * 1.12, 2),
      stop_price: round(h.avg_cost * 0.93, 2),
      reason: 'Within swing tolerance — hold with -7% stop.',
    };
  }

  // Default: Core / Positional Investor Mode (respects ETFs, Large Caps, bounce recovery, and avoids panic selling)
  if (pnlPct >= 25) {
    return {
      action: 'HOLD WINNER (TRAIL)',
      severity: 'PASS',
      target_price: round(lastClose * 1.25, 2),
      stop_price: round(dma50 || lastClose * 0.90, 2),
      reason: `Up +${pnlPct}%. Compounding winner — hold & trail stop near ₹${round(dma50 || lastClose * 0.90, 2)}.`,
    };
  }
  if (pnlPct >= 10) {
    return {
      action: 'HOLD / BOOK PARTIAL',
      severity: 'PASS',
      target_price: round(lastClose * 1.18, 2),
      stop_price: round(h.avg_cost, 2),
      reason: `Up +${pnlPct}%. Trend profitable — hold core or trim 25-50% into strength.`,
    };
  }
  if (isEtf) {
    return {
      action: 'HOLD (CORE ETF)',
      severity: 'PASS',
      target_price: round(Math.max(h.avg_cost * 1.15, lastClose * 1.12), 2),
      stop_price: null,
      reason: `${pnlPct}% index/commodity ETF — never panic-sell ETFs on dips; hold through cycle.`,
    };
  }
  if (pnlPct <= -30 && !isLargeCap && above50 === false && above200 === false) {
    return {
      action: 'REVIEW / SWITCH ON BOUNCE',
      severity: 'FAILED',
      target_price: round(dma50 || h.avg_cost * 0.85, 2),
      stop_price: round(lastClose * 0.92, 2),
      reason: `Down ${pnlPct}% below 50 & 200 DMA — freeze fresh buying; trim/rotate on bounce toward ₹${round(dma50 || h.avg_cost * 0.85, 2)}.`,
    };
  }
  if (pnlPct <= -20 && above50 === true) {
    return {
      action: 'HOLD BOUNCE (WAIT)',
      severity: 'DELAYED',
      target_price: round(dma200 || h.avg_cost, 2),
      stop_price: round(dma50 * 0.96, 2),
      reason: `Down ${pnlPct}%, but reclaiming 50 DMA — hold recovery rally before deciding.`,
    };
  }
  if (isLargeCap && pnlPct < 0) {
    return {
      action: 'HOLD (CORE BLUECHIP)',
      severity: 'EOD',
      target_price: round(Math.max(h.avg_cost * 1.15, dma200 || lastClose * 1.12), 2),
      stop_price: round((dma200 || lastClose) * 0.88, 2),
      reason: `Bluechip in ${pnlPct}% pullback — hold for earnings/market cycle recovery; avoid panic exit.`,
    };
  }
  if (pnlPct <= -15) {
    return {
      action: 'HOLD (FREEZE AVERAGING)',
      severity: 'DELAYED',
      target_price: round(dma50 || h.avg_cost, 2),
      stop_price: round(lastClose * 0.88, 2),
      reason: `Down ${pnlPct}% below key averages — hold current qty, do NOT average down until it reclaims 50 DMA (₹${round(dma50 || lastClose * 1.08, 2)}).`,
    };
  }
  return {
    action: 'HOLD STEADY',
    severity: 'EOD',
    target_price: round(Math.max(h.avg_cost * 1.18, lastClose * 1.15), 2),
    stop_price: round(Math.min(h.avg_cost * 0.85, (dma200 || lastClose) * 0.90), 2),
    reason: above200
      ? 'Healthy holding above 200 DMA — hold calmly.'
      : 'Normal consolidation range — hold and watch 50/200 DMA.',
  };
}

async function livePortfolioSummary(mode = 'investor') {
  const stored = readLocalHoldings();
  if (stored.length === 0) {
    return envelope(
      new Date().toISOString(),
      'LIVE',
      {
        nav: 0,
        cash: 0,
        equity_value: 0,
        invested_pct: 0,
        drawdown_pct: 0,
        unrealised_pnl: 0,
        realised_pnl: 0,
        positions_count: 0,
        holdings: [],
        nav_history: [],
        reconciliation: null,
      },
      [{ name: 'portfolio_store', passed: true, message: 'No holdings uploaded yet. Import CSV holdings for live Buy/Hold/Exit advice.' }],
    );
  }

  const enriched = await mapPool(stored, 12, async (h) => {
    try {
      const q = await Promise.race([
        yahooFinance.getQuote(h.symbol),
        new Promise((_, reject) => setTimeout(() => reject(new Error('Quote timeout')), 5000)),
      ]);
      const last = round(q.price, 2) ?? h.closing_price ?? h.avg_cost;
      const invested = h.qty * h.avg_cost;
      const mv = round(h.qty * last, 2);
      const pnl = round(mv - invested, 2);
      const pnlPct = invested > 0 ? round((pnl / invested) * 100, 2) : 0;
      const holdDays = h.buy_date ? Math.max(0, Math.floor((Date.now() - Date.parse(h.buy_date)) / 86400000)) : null;
      const advice = evaluateHoldingAdvice(h, last, pnlPct, q, mode);
      return {
        symbol: h.symbol,
        qty: h.qty,
        avg_cost: round(h.avg_cost, 2),
        last_close: last,
        market_value: mv,
        unrealised_pnl: pnl,
        unrealised_pct: pnlPct,
        holding_days: holdDays,
        tax_bucket: holdDays != null && holdDays >= 365 ? 'LTCG' : 'STCG',
        days_to_ltcg: holdDays != null ? Math.max(0, 365 - holdDays) : '—',
        weight_pct: 0,
        advice,
      };
    } catch {
      const last = h.closing_price || h.avg_cost;
      const mv = round(h.qty * last, 2);
      const invested = h.qty * h.avg_cost;
      const pnl = round(mv - invested, 2);
      const pnlPct = invested > 0 ? round((pnl / invested) * 100, 2) : 0;
      const advice = evaluateHoldingAdvice(h, last, pnlPct, null, mode);
      return {
        symbol: h.symbol,
        qty: h.qty,
        avg_cost: round(h.avg_cost, 2),
        last_close: h.closing_price || null,
        market_value: mv,
        unrealised_pnl: pnl,
        unrealised_pct: pnlPct,
        holding_days: null,
        tax_bucket: 'STCG',
        days_to_ltcg: '—',
        weight_pct: 0,
        advice,
      };
    }
  });

  const totalEq = round(enriched.reduce((s, r) => s + (r.market_value || 0), 0), 2);
  const totalPnl = round(enriched.reduce((s, r) => s + (r.unrealised_pnl || 0), 0), 2);
  for (const r of enriched) {
    r.weight_pct = totalEq > 0 ? round(((r.market_value || 0) / totalEq) * 100, 1) : 0;
  }

  return envelope(
    new Date().toISOString(),
    'LIVE',
    {
      nav: totalEq,
      cash: 0,
      equity_value: totalEq,
      invested_pct: totalEq > 0 ? 100 : 0,
      drawdown_pct: 0,
      unrealised_pnl: totalPnl,
      realised_pnl: 0,
      positions_count: enriched.length,
      holdings: enriched,
      nav_history: [],
      reconciliation: null,
    },
    [{ name: 'live_portfolio_valuation', passed: true, message: 'Live NSE valuation & Hold/Exit recommendations active.' }],
  );
}

function liveImportHoldings(holdings) {
  const clean = (holdings || []).filter((h) => h.symbol && h.qty > 0 && h.avg_cost > 0);
  writeLocalHoldings(clean);
  return envelope(new Date().toISOString(), 'LIVE', { imported: clean.length, positions_count: clean.length });
}

function liveImportCsv(csvText) {
  const rows = parse(csvText, { columns: true, skip_empty_lines: true, trim: true });
  const map = new Map();
  for (const row of rows) {
    const norm = {};
    for (const [k, v] of Object.entries(row)) {
      norm[k.toLowerCase().trim()] = v;
    }
    const sym = String(norm.symbol || norm['stock symbol'] || norm['stock name'] || norm.ticker || '').replace(/\.NS$/i, '').trim().toUpperCase();
    const qty = Number(norm.qty ?? norm.quantity ?? norm.shares ?? 0);
    const price = Number(norm.price ?? norm.avg_cost ?? norm['avg cost'] ?? norm['buy price'] ?? norm.avg ?? 0);
    const side = String(norm.side || norm.type || 'BUY').toUpperCase();
    if (!sym || !Number.isFinite(qty) || qty <= 0 || !Number.isFinite(price) || price <= 0) continue;

    const cur = map.get(sym) || { symbol: sym, qty: 0, costSum: 0, buy_date: norm.date || null };
    if (side === 'SELL') {
      cur.qty = Math.max(0, cur.qty - qty);
      cur.costSum = cur.qty * (cur.qty > 0 ? cur.costSum / (cur.qty + qty) : 0);
    } else {
      cur.qty += qty;
      cur.costSum += qty * price;
    }
    map.set(sym, cur);
  }
  const holdings = [...map.values()]
    .filter((h) => h.qty > 0)
    .map((h) => ({
      symbol: h.symbol,
      qty: h.qty,
      avg_cost: round(h.costSum / h.qty, 2),
      buy_date: h.buy_date,
    }));
  writeLocalHoldings(holdings);
  return envelope(new Date().toISOString(), 'LIVE', { imported: holdings.length, positions_count: holdings.length });
}

function buildMacroNarrative(regime, globalCues, vixPrice) {
  const sp = globalCues.find((c) => c.key === 'sp500');
  const brent = globalCues.find((c) => c.key === 'brent');
  const notes = [];
  if (regime?.summary) notes.push(regime.summary);
  if (sp?.change_pct != null) {
    notes.push(sp.change_pct >= 0.3
      ? `Global tailwind: US S&P 500 up ${sp.change_pct}%.`
      : sp.change_pct <= -0.5
        ? `Global caution: US S&P 500 down ${sp.change_pct}% — avoid aggressive gap-up chasing.`
        : `US markets flat (${sp.change_pct}%).`);
  }
  if (brent?.price != null && brent.price >= 85) {
    notes.push(`Brent Crude elevated ($${brent.price}) — watch oil-sensitive Paint/Aviation margins.`);
  }
  if (vixPrice != null && vixPrice > 18) {
    notes.push(`India VIX elevated (${vixPrice}) — use smaller size and wider ATR stops.`);
  }
  return notes.join(' ');
}

async function liveOverview() {
  const [regime, globalCues] = await Promise.all([
    getMarketRegime().catch(() => null),
    getGlobalMacroCues().catch(() => []),
  ]);
  const [ranked, news, portfolio] = await Promise.all([
    getFastScannedStocks(regime).catch(() => []),
    getMarketNews().catch(() => []),
    livePortfolioSummary().catch(() => ({ payload: {} })),
  ]);

  if (!regime?.nifty?.price && ranked.length === 0) {
    return null;
  }

  const trendState = regime?.regime === 'RISK_ON' ? 'ON' : regime?.regime === 'RISK_OFF' ? 'OFF' : 'NEUTRAL';
  const positiveBreadth = ranked.length > 0
    ? round((ranked.filter((r) => (r.r6_pct ?? 0) > 0 || r.above_sma200).length / ranked.length) * 100, 1)
    : null;
  const buySetups = ranked.filter((r) => r.trade_worthy || r.setup === 'BREAKOUT' || r.setup === 'HIGH_VELOCITY_BREAKOUT');
  const avoidSetups = ranked
    .filter((r) => !r.trade_worthy && (r.verdict === 'AVOID' || r.verdict === 'SELL' || r.score < 55))
    .slice(0, 5);
  const exitHoldings = (portfolio.payload?.holdings || []).filter((h) => {
    const a = String(h.advice?.action || '');
    return a.includes('EXIT') || a.includes('SWITCH') || a.includes('BOOK');
  });

  return envelope(
    regime?.asOf || new Date().toISOString(),
    'LIVE',
    {
      source_mode: 'YAHOO_LIVE',
      global_cues: globalCues,
      market_pulse: {
        nifty50: regime?.nifty?.price ?? null,
        nifty50_change_pct: regime?.nifty?.changePercent ?? null,
        nifty500: null,
        india_vix: regime?.vix?.price ?? null,
        india_vix_status: regime?.vix?.status || 'NORMAL',
        breadth_pct: positiveBreadth,
        regime: {
          trend_state: trendState,
          regime_label: regime?.regime || 'NEUTRAL',
          exposure_E: regime?.regimeMultiplier ?? 0.5,
          rule_explanation: buildMacroNarrative(regime, globalCues, regime?.vix?.price),
          signals: regime?.signals || [],
        },
      },
      what_changed: (news || []).slice(0, 6).map((n, i) => ({
        event_id: `NEWS-${i + 1}`,
        title: n.title || n.headline || 'Market Update',
        type: 'NEWS',
        source: n.source || 'Market Feed',
        date: n.pubDate || n.publishedAt || new Date().toISOString().slice(0, 10),
        in_portfolio: false,
      })),
      shortlist: ranked.slice(0, 15),
      avoid_list: avoidSetups,
      portfolio_alerts: exitHoldings,
      excluded_summary: { total: ranked.length, eligible: buySetups.length },
      portfolio_watch: portfolio.payload || {},
      action_centre: buySetups.slice(0, 8).map((r) => ({
        symbol: r.symbol,
        side: 'BUY',
        qty: 'Setup',
        limit_price: r.entry ?? r.close,
        stop: r.stop,
        t1: r.t1,
        score: r.score,
        whats_right: r.whats_right,
        reason: `${r.setup} (Score ${r.score})`,
      })),
      operations: { chain_valid: true, chain_length: 0, unread_alerts: exitHoldings.length },
    },
    [{ name: 'live_market_feed', passed: true, message: 'Live NSE, Global Macro & Decision Engine active' }],
  );
}

async function liveDiscover(args = {}) {
  const regime = await getMarketRegime().catch(() => null);
  let items = await getFastScannedStocks(regime).catch(() => []);
  const q = String(args.search || '').trim().toUpperCase();

  if (q && !items.some((x) => x.symbol === q) && /^[A-Z0-9._&-]{2,15}$/.test(q)) {
    const matchMeta = UNIVERSE_200.find((u) => u.symbol === q) || { symbol: q, name: q };
    const extra = await scoreFastSymbol(matchMeta, regime).catch(() => null);
    if (extra) items = [extra, ...items];
  }

  if (items.length === 0 && !regime?.nifty?.price) {
    return null;
  }

  let filtered = items;
  if (q) filtered = filtered.filter((r) => r.symbol.includes(q) || String(r.name || '').toUpperCase().includes(q));
  if (args.flag_filter === 'BUY_CANDIDATE') filtered = filtered.filter((r) => r.trade_worthy);
  else if (args.flag_filter === 'ABOVE_SMA200') filtered = filtered.filter((r) => r.above_sma200);

  const sortCol = args.sort_by || 'rank';
  const asc = args.sort_dir !== 'desc';
  filtered = [...filtered].sort((a, b) => {
    const av = a[sortCol] ?? 0;
    const bv = b[sortCol] ?? 0;
    if (typeof av === 'string') return asc ? av.localeCompare(String(bv)) : String(bv).localeCompare(av);
    return asc ? av - bv : bv - av;
  });

  const page = Math.max(1, Number(args.page || 1));
  const pageSize = Math.max(5, Number(args.page_size || 40));
  const start = (page - 1) * pageSize;

  return envelope(
    new Date().toISOString(),
    'LIVE',
    { items: filtered.slice(start, start + pageSize), total: filtered.length, page, page_size: pageSize },
    [{ name: 'live_market_feed', passed: true, message: 'Live NSE stock screener active' }],
  );
}

function buildAdvisorPayload(pkt, globalCues, expertObj, heldPos = null) {
  const pb = pkt.swingPlaybook || {};
  const qc = pkt.quantConsensus || {};
  const pm = pkt.profitMaximizer || {};
  const t = pkt.technicals || {};
  const ex = expertObj || generateDeterministicExpertSynthesis(pkt);

  const pillars = qc.pillars || [];
  const whatsRight = [
    ...(ex.bullResearcher?.evidence || []),
    ...pillars.filter((p) => p.score >= p.maxScore * 0.7).map((p) => `${p.name}: ${p.summary}`),
    ...(pb.why || []),
  ];
  const whatsWrong = [
    ...(ex.bearResearcher?.evidence || []),
    ...pillars.filter((p) => p.score < p.maxScore * 0.55).map((p) => `${p.name}: ${p.summary}`),
    ...(ex.riskManager?.keyRisks || []),
  ];

  const holdingAdvice = heldPos
    ? evaluateHoldingAdvice(heldPos, pkt.quote.price, round(((pkt.quote.price - heldPos.avg_cost) / heldPos.avg_cost) * 100, 2), pkt.quote)
    : null;

  return {
    verdict: ex.chiefStrategist?.overallVerdict || qc.overallVerdict || qc.verdict || ex.trader?.action || pb.bias || 'WAIT',
    confidence: ex.chiefStrategist?.confidenceScore ?? ex.trader?.confidence ?? 5,
    action_summary: ex.chiefStrategist?.actionableSummary || ex.trader?.plan || qc.actionSummary || pb.explain?.howToTrade,
    debate_winner: ex.researchManager?.winner || (qc.score >= 65 ? 'BULL THESIS' : 'CAUTIOUS'),
    debate_reason: ex.researchManager?.why || '',
    bull_thesis: ex.bullResearcher?.thesis || '',
    bear_thesis: ex.bearResearcher?.thesis || '',
    whats_right: [...new Set(whatsRight.filter(Boolean))].slice(0, 6),
    whats_wrong: [...new Set(whatsWrong.filter(Boolean))].slice(0, 6),
    entry: round(ex.trader?.entryPrice ?? qc.executionLevels?.entryPrice ?? pb.levels?.entry, 2),
    stop: round(ex.trader?.stopLoss ?? qc.executionLevels?.stopLoss ?? pb.levels?.stop, 2),
    t1: round(ex.trader?.t1 ?? qc.executionLevels?.target1 ?? pb.levels?.t1, 2),
    t2: round(ex.trader?.t2 ?? qc.executionLevels?.target2 ?? pb.levels?.t2, 2),
    risk_reward: ex.trader?.riskReward || qc.executionLevels?.riskRewardRatio || (pb.riskRewardT1 ? `${pb.riskRewardT1}:1` : '—'),
    position_size: ex.trader?.positionSize || (pm.positionSizing?.shares ? `${pm.positionSizing.shares} shares` : '—'),
    holding_period: ex.trader?.holdingPeriod || '3–10 days',
    smart_money: qc.smartMoney || null,
    pillars,
    roadmap: qc.freeRideRoadmap || null,
    mid_term: ex.chiefStrategist?.midTerm || null,
    long_term: ex.chiefStrategist?.longTerm || null,
    engine_label: ex.pipeline?.engine || 'Deterministic Quant Desk',
    ai_available: isInitialized(),
    global_cues: globalCues,
    holding_advice: holdingAdvice,
    setup: pb.setup || 'WAIT',
    bias: pb.bias || 'NEUTRAL',
    quality_score: round(qc.score ?? pb.qualityScore, 1),
    rsi: round(t.indicators?.rsi?.value ?? t.rsi14 ?? t.rsi, 1),
    ema20: round(t.indicators?.ema?.ema21 ?? t.indicators?.ema?.ema9 ?? t.indicators?.movingAverages?.ema20 ?? t.ema20, 2),
    ema50: round(t.indicators?.ema?.ema50 ?? t.indicators?.movingAverages?.ema50 ?? t.ema50, 2),
    adx: round(t.indicators?.adx?.adx ?? t.adx14 ?? t.adx, 1),
    rs_rating: round(pkt.relativeStrength?.rsRating, 0),
    how_to_trade: pb.explain?.howToTrade || '',
    why: pb.why || [],
  };
}

async function liveStockDetail(symbol, { deepAi = false } = {}) {
  if (process.env.STOCKSAGE_OFFLINE_TEST === '1' || process.env.STOCKSAGE_DISABLE_LIVE_FALLBACK === 'true') {
    return null;
  }
  const sym = String(symbol || '').trim().toUpperCase();
  if (!sym) return null;

  const [pkt, globalCues] = await Promise.all([
    aggregateStockData(sym).catch(() => null),
    getGlobalMacroCues().catch(() => []),
  ]);
  if (!pkt || !pkt.quote) return null;

  const held = readLocalHoldings().find((h) => h.symbol === sym) || null;
  const expertObj = deepAi ? await runExpertPipeline(pkt) : generateDeterministicExpertSynthesis(pkt);

  const hist = pkt.chartData || pkt.historical || [];
  const mom = calcMomentumFromBars(hist);
  const candles = hist.map((b) => ({
    time: b.date,
    close: round(b.close, 2),
    adj_close: round(b.close, 2),
    volume: b.volume || 0,
  }));

  const advisor = buildAdvisorPayload(pkt, globalCues, expertObj, held);

  return envelope(
    pkt.fetchedAt,
    'LIVE',
    {
      found: true,
      symbol: sym,
      name: pkt.quote.name || sym,
      series: pkt.quote.exchange || 'NSE',
      last_close: round(pkt.quote.price, 2),
      change_pct: round(pkt.quote.changePercent, 2),
      sma200: round(pkt.quote.twoHundredDayAvg || pkt.technicals?.indicators?.ema?.ema200 || pkt.technicals?.indicators?.movingAverages?.ema200, 2),
      high_52w: round(pkt.quote.fiftyTwoWeekHigh, 2),
      low_52w: round(pkt.quote.fiftyTwoWeekLow, 2),
      atr14: round(pkt.technicals?.indicators?.atr?.value ?? pkt.technicals?.indicators?.atr, 2),
      median_val_cr: round(((pkt.quote.avgVolume || pkt.quote.volume || 0) * (pkt.quote.price || 0)) / 1e7, 2),
      pe: round(pkt.quote.pe, 2),
      market_cap_cr: pkt.quote.marketCap ? round(pkt.quote.marketCap / 1e7, 0) : null,
      held_qty: held?.qty || 0,
      candles,
      factors: {
        rank: advisor.quality_score >= 70 ? 'TOP TIER' : advisor.quality_score >= 50 ? 'WATCH' : 'WEAK',
        score: advisor.quality_score,
        r6: mom.r6 != null ? mom.r6 / 100 : null,
        r12: mom.r12 != null ? mom.r12 / 100 : null,
        vol: mom.vol != null ? mom.vol / 100 : null,
        flags: `${advisor.verdict} (${advisor.setup})`,
      },
      universe: { reasons: advisor.verdict },
      events: (pkt.news || []).slice(0, 8).map((n, idx) => ({
        event_id: `NEWS-${sym}-${idx + 1}`,
        type: 'NEWS',
        ratio: 'LIVE',
        amount: 0,
        source: n.source || 'News Feed',
        date: n.pubDate || '',
        title: n.title,
      })),
      live_analysis: advisor,
    },
    [{ name: 'live_market_feed', passed: true, message: 'Decision Engine, Macro Cues & Chart active' }],
    deepAi ? 'live-tauric-ai-desk' : 'live-quant-advisor',
  );
}

async function liveIntelligence() {
  const [news, cues] = await Promise.all([
    getMarketNews().catch(() => []),
    getGlobalMacroCues().catch(() => []),
  ]);
  return envelope(
    new Date().toISOString(),
    'LIVE',
    {
      events: (news || []).map((n, idx) => ({
        event_id: `NEWS-${idx + 1}`,
        symbol: 'NIFTY50',
        event_type: 'MARKET_NEWS',
        ex_date: n.pubDate || new Date().toISOString().slice(0, 10),
        first_tradable_session: n.pubDate || new Date().toISOString().slice(0, 10),
        source: n.source || 'Indian Market News',
        confidence: 'LIVE',
        why_relevant: n.title || n.headline || '',
      })),
      global_transmission: cues.map((c) => ({
        channel: `${c.label}: ${c.unit}${c.price ?? '—'} (${c.change_pct != null ? `${c.change_pct >= 0 ? '+' : ''}${c.change_pct}%` : '—'})`,
        summary: 'Tracked live via global macro feed for Indian sector & FII flow risk.',
      })),
    },
  );
}

async function handleV3LiveFallback(action, args = {}) {
  if (process.env.STOCKSAGE_OFFLINE_TEST === '1' || process.env.STOCKSAGE_DISABLE_LIVE_FALLBACK === 'true') {
    return null;
  }
  try {
    if (action === 'overview') return await liveOverview();
    if (action === 'regime') {
      const ov = await liveOverview();
      if (!ov) return null;
      return envelope(ov.as_of, 'LIVE', { current: ov.payload.market_pulse.regime, history: [] }, ov.data_quality.checks);
    }
    if (action === 'discover') return await liveDiscover(args);
    if (action === 'stock_detail') return await liveStockDetail(args.symbol, { deepAi: Boolean(args.deep_ai) });
    if (action === 'intelligence') return await liveIntelligence();
    if (action === 'portfolio_summary') return await livePortfolioSummary(args.mode || 'investor');
    if (action === 'portfolio_import') return liveImportCsv(args.csv_text || '');
    if (action === 'portfolio_scenario') {
      const cur = await livePortfolioSummary();
      const shock = Number(args.market_shock_pct ?? -10);
      const nav = cur.payload.nav || 0;
      const shockedNav = round(nav * (1 + shock / 100), 2);
      return envelope(cur.as_of, 'LIVE', {
        scenario: `${shock}% Market Shock`,
        current_nav: nav,
        shocked_nav: shockedNav,
        nav_impact_inr: round(shockedNav - nav, 2),
        nav_impact_pct: shock,
        holdings: [],
      });
    }
    if (action === 'alerts') {
      return envelope(new Date().toISOString(), 'LIVE', { alerts: [] });
    }
  } catch (err) {
    console.warn(`[v3LiveFallback] ${action} failed:`, err.message);
  }
  return null;
}

module.exports = { handleV3LiveFallback, liveStockDetail, liveImportHoldings };
