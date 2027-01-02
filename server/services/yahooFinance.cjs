// Yahoo Finance service — fetches stock data for Indian (NSE/BSE) stocks using yahoo-finance2 to bypass crumb issues
const cache = require('../utils/cache.cjs');
const { limiters } = require('../utils/rateLimiter.cjs');
const YahooFinance = require('yahoo-finance2').default;
const yahooFinance = new YahooFinance({ suppressNotices: ['yahooSurvey', 'ripHistorical'] });

// Suppress unhandled notices from yahoo-finance2 (removed)

// Convert NSE symbol to Yahoo Finance format
function toYahooSymbol(symbol) {
  const s = symbol.toUpperCase().trim();
  if (s.startsWith('^') || s.includes('=') || s.endsWith('.NS') || s.endsWith('.BO')) return s;
  return `${s}.NS`; // Default to NSE
}

// Get real-time quote for a stock
async function getQuote(symbol) {
  const ySymbol = toYahooSymbol(symbol);
  const cacheKey = `quote:${ySymbol}`;
  const cached = cache.get(cacheKey);
  if (cached) return cached;

  try {
    await limiters.yahooFinance.acquire();
    const q = await yahooFinance.quote(ySymbol);
    
    if (!q) {
      throw new Error(`No data found for ${symbol}`);
    }

    const result = {
      symbol: symbol.toUpperCase(),
      yahooSymbol: ySymbol,
      name: q.longName || q.shortName || symbol,
      price: q.regularMarketPrice || 0,
      previousClose: q.regularMarketPreviousClose || 0,
      open: q.regularMarketOpen || 0,
      dayHigh: q.regularMarketDayHigh || 0,
      dayLow: q.regularMarketDayLow || 0,
      volume: q.regularMarketVolume || 0,
      avgVolume: q.averageDailyVolume10Day || q.averageDailyVolume3Month || 0,
      change: q.regularMarketChange || 0,
      changePercent: q.regularMarketChangePercent || 0,
      marketCap: q.marketCap || 0,
      pe: q.trailingPE || null,
      eps: q.epsTrailingTwelveMonths || null,
      fiftyTwoWeekHigh: q.fiftyTwoWeekHigh || 0,
      fiftyTwoWeekLow: q.fiftyTwoWeekLow || 0,
      fiftyDayAvg: q.fiftyDayAverage || 0,
      twoHundredDayAvg: q.twoHundredDayAverage || 0,
      dividendYield: q.dividendYield || null,
      sector: 'N/A', // Basic quote doesn't include sector/industry, but it's acceptable for technicals
      industry: 'N/A',
      exchange: q.exchange || 'NSE',
      currency: q.currency || 'INR',
    };

    cache.set(cacheKey, result, 300); // 5-min cache
    return result;
  } catch (err) {
    console.warn(`[YahooFinance] Quote API failed for ${symbol} (${err.message}). Attempting historical OHLCV fallback...`);
    try {
      const hist = await getHistorical(symbol, '1mo', '1d');
      if (hist && hist.length > 0) {
        const last = hist[hist.length - 1];
        const prev = hist.length > 1 ? hist[hist.length - 2] : last;
        const change = Math.round((last.close - prev.close) * 100) / 100;
        const changePercent = prev.close ? Math.round(((last.close - prev.close) / prev.close) * 10000) / 100 : 0;
        const highs = hist.map(h => h.high || h.close);
        const lows = hist.map(h => h.low || h.close);
        const vols = hist.map(h => h.volume || 0);
        const avgVol = vols.length ? Math.round(vols.reduce((a, b) => a + b, 0) / vols.length) : 0;

        const fallback = {
          symbol: symbol.toUpperCase(),
          yahooSymbol: ySymbol,
          name: symbol.toUpperCase(),
          price: last.close,
          previousClose: prev.close,
          open: last.open || last.close,
          dayHigh: last.high || last.close,
          dayLow: last.low || last.close,
          volume: last.volume || 0,
          avgVolume: avgVol,
          change,
          changePercent,
          marketCap: 0,
          pe: null,
          eps: null,
          fiftyTwoWeekHigh: Math.max(...highs),
          fiftyTwoWeekLow: Math.min(...lows),
          fiftyDayAvg: last.close,
          twoHundredDayAvg: last.close,
          dividendYield: null,
          sector: 'Equities',
          industry: 'Equities',
          exchange: 'NSE',
          currency: 'INR',
        };
        cache.set(cacheKey, fallback, 300);
        return fallback;
      }
    } catch (fallbackErr) {
      console.error(`[YahooFinance] Historical fallback failed for ${symbol}:`, fallbackErr.message);
    }
    throw err;
  }
}

// Get historical OHLCV data
async function getHistorical(symbol, range = '6mo', interval = '1d') {
  const ySymbol = toYahooSymbol(symbol);
  const cacheKey = `historical:${ySymbol}:${range}:${interval}`;
  const cached = cache.get(cacheKey);
  if (cached) return cached;

  try {
    await limiters.yahooFinance.acquire();
    
    // Calculate dates
    const now = new Date();
    let period1 = new Date();
    if (range === '6mo') period1.setMonth(now.getMonth() - 6);
    else if (range === '1y') period1.setFullYear(now.getFullYear() - 1);
    else period1.setMonth(now.getMonth() - 1); // fallback 1 month

    // Use chart() instead of deprecated historical() so intraday null-close bars never throw
    const chartRes = await yahooFinance.chart(ySymbol, {
      period1,
      period2: now,
      interval,
    });
    const quotes = chartRes?.quotes || [];

    if (!quotes.length) {
      throw new Error(`No historical data for ${symbol}`);
    }

    const seenDates = new Set();
    const ohlcv = [];
    for (const d of quotes) {
      if (!d || !d.date || d.close == null || d.close <= 0) continue;
      const dateStr = new Date(d.date).toISOString().split('T')[0];
      if (seenDates.has(dateStr)) continue;
      seenDates.add(dateStr);
      ohlcv.push({
        date: dateStr,
        timestamp: Math.floor(new Date(d.date).getTime() / 1000),
        open: d.open || d.close,
        high: d.high || d.close,
        low: d.low || d.close,
        close: d.close,
        volume: d.volume || 0,
      });
    }

    if (!ohlcv.length) {
      throw new Error(`No closed historical bars for ${symbol}`);
    }

    cache.set(cacheKey, ohlcv, 3600); // 1-hour cache
    return ohlcv;
  } catch (err) {
    console.error(`[YahooFinance] Historical error for ${symbol}:`, err.message);
    throw err;
  }
}

// Search for stocks by name/symbol
async function searchStocks(query) {
  const cacheKey = `search:${query.toLowerCase()}`;
  const cached = cache.get(cacheKey);
  if (cached) return cached;

  try {
    await limiters.yahooFinance.acquire();
    const data = await yahooFinance.search(query);
    
    const results = (data?.quotes || [])
      .filter(q => q.exchange === 'NSI' || q.exchange === 'BSE' || q.exchDisp === 'NSE' || q.exchDisp === 'BSE' || (q.symbol && (q.symbol.endsWith('.NS') || q.symbol.endsWith('.BO'))))
      .map(q => ({
        symbol: q.symbol.replace('.NS', '').replace('.BO', ''),
        yahooSymbol: q.symbol,
        name: q.longname || q.shortname || q.symbol,
        exchange: q.exchDisp || q.exchange,
        type: q.typeDisp || q.quoteType,
      }));

    // Deduplicate by symbol
    const unique = [];
    const seen = new Set();
    for (const r of results) {
      if (!seen.has(r.symbol)) {
        seen.add(r.symbol);
        unique.push(r);
      }
    }

    cache.set(cacheKey, unique, 86400); // 24-hour cache for search
    return unique.slice(0, 10);
  } catch (err) {
    console.error(`[YahooFinance] Search error:`, err.message);
    return [];
  }
}

module.exports = { getQuote, getHistorical, searchStocks, toYahooSymbol };
