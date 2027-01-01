// Multi-format broker portfolio statement parser (.pdf, .xlsx, .xls, .csv) with ISIN -> NSE/BSE symbol mapping.
const XLSX = require('xlsx');
const { parse } = require('csv-parse/sync');
const { PDFParse } = require('pdf-parse');

const ISIN_TO_SYMBOL_MAP = {
  INE618L01018: '5PAISA',
  INE117A01022: 'ABB',
  INE012A01025: 'ACC',
  INE793A01012: 'ACCELYA',
  INE062D01024: 'ALICON',
  INE1YPB01014: 'AGL.BO',
  INE418H01029: 'ALLCARGO',
  INE263A01024: 'BEL',
  INE836A01035: 'BSOFT',
  INE0BV301023: 'MAPMYINDIA',
  INE522F01014: 'COALINDIA',
  INE111A01025: 'CONCOR',
  INE509F01029: 'CUPID',
  INE07O001026: 'EASEMYTRIP',
  INE171A01029: 'FEDERALBNK',
  INE131A01031: 'GMDCLTD',
  INE419U01012: 'HAPPSTMNDS',
  INE860A01027: 'HCLTECH',
  INE040A01034: 'HDFCBANK',
  INE549A01026: 'HCC',
  INF109KC1NT3: 'GOLDIETF',
  INF109KC1Y56: 'SILVERIETF',
  INE092T01019: 'IDFCFIRSTB',
  INE242A01010: 'IOC',
  INE095A01012: 'INDUSINDBK',
  INE154A01025: 'ITC',
  INE070D01027: 'JAICORPLTD',
  INE0BJO01010: 'JPL',
  INE121E01018: 'JSWENERGY',
  INE880J01026: 'JSWINFRA',
  INE599M01018: 'JUSTDIAL',
  INE619B01017: 'NEWGEN',
  INF732E01045: 'JUNIORBEES',
  INF204KB1V68: 'MID150BEES',
  INF204KB14I2: 'NIFTYBEES',
  INE584A01023: 'NMDC',
  INE0ONG01011: 'NTPCGREEN',
  INE733E01010: 'NTPC',
  INE0DK501011: 'PPLPHARMA',
  INE877F01012: 'PTC',
  INE411H01032: 'RSYSTEMS',
  INE602W01027: 'SENCO',
  INE964H01014: 'SEPC',
  INE062A01020: 'SBIN',
  INE660A01013: 'SUNDARMFIN',
  INE040H01021: 'SUZLON',
  INE467B01029: 'TCS',
  INE142M01025: 'TATATECH',
  INE763I01026: 'TARIL',
  INE735W01017: 'UTKARSHBNK',
  INE200M01039: 'VBL',
  INE299N01021: 'WAAREERTL',
  // Common NSE bluechips
  INE002A01018: 'RELIANCE',
  INE009A01021: 'INFY',
  INE090A01021: 'ICICIBANK',
  INE018A01030: 'LT',
  INE155A01022: 'TATAMOTORS',
  INE044A01036: 'SUNPHARMA',
  INE397D01024: 'BHARTIARTL',
  INE030A01027: 'HINDUNILVR',
  INE238A01034: 'AXISBANK',
  INE237A01028: 'KOTAKBANK',
  INE081A01012: 'TATASTEEL',
  INE102D01028: 'TITAN',
  INE752E01010: 'POWERGRID',
  INE123W01016: 'PAYTM',
  INE758T01015: 'ZOMATO',
  INE009N01054: 'NYKAA',
  INE917I01012: 'CDSL',
  INE118H01025: 'ANGELONE',
  INE585B01010: 'MARUTI',
  INE245A01021: 'BAJFINANCE',
  INE918I01018: 'BAJAJFINSV',
  INE213A01029: 'ONGC',
  INE021A01026: 'ASIANPAINT',
  INE047A01021: 'GRASIM',
  INE019A01038: 'JSWSTEEL',
  INE028A01039: 'BANKBARODA',
  INE084A01016: 'PNB',
};

function num(val) {
  if (val == null) return 0;
  const n = Number(String(val).replace(/[₹,\s]/g, ''));
  return Number.isFinite(n) ? n : 0;
}

function cleanCompanyToSymbol(name) {
  return String(name || '')
    .toUpperCase()
    .replace(/\b(LIMITED|LTD\.?|PVT\.?|PRIVATE|CORP\.?|CORPORATION|INDIA|IND\.?|SOLN\.?|SOLUTIONS|TECHNO|TECHNOLOGIES)\b/g, '')
    .replace(/[^A-Z0-9]/g, '')
    .slice(0, 14);
}

function resolveSymbol({ isin, symbol, name }) {
  const cleanIsin = String(isin || '').trim().toUpperCase();
  if (cleanIsin && ISIN_TO_SYMBOL_MAP[cleanIsin]) {
    return ISIN_TO_SYMBOL_MAP[cleanIsin];
  }
  const cleanSym = String(symbol || '').trim().toUpperCase().replace(/\.NS$/i, '');
  if (cleanSym) return cleanSym;
  return cleanCompanyToSymbol(name);
}

function parseGrowwPdfText(text) {
  const lines = String(text || '')
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);

  const inlineRows = [];
  const leftRows = [];
  const rightRows = [];

  for (const line of lines) {
    // Inline table: "STOCK NAME   INE123A01012   10   350.5 ..."
    const inlineMatch = line.match(/^(.+?)\s+(IN[EF][A-Z0-9]{9})\s+(\d+(?:\.\d+)?)\s+([0-9,]+(?:\.[0-9]+)?)(?:\s+([0-9,]+(?:\.[0-9]+)?))?/i);
    if (inlineMatch) {
      inlineRows.push({
        symbol: resolveSymbol({ isin: inlineMatch[2], name: inlineMatch[1] }),
        name: inlineMatch[1].trim(),
        isin: inlineMatch[2].toUpperCase(),
        qty: num(inlineMatch[3]),
        avg_cost: num(inlineMatch[4]),
      });
      continue;
    }

    // Left table page 1-2: "5PAISA CAPITAL LIMITED   INE618L01018   30"
    const leftMatch = line.match(/^(.+?)\s+(IN[EF][A-Z0-9]{9})\s+(\d+(?:\.\d+)?)$/i);
    if (leftMatch) {
      leftRows.push({
        name: leftMatch[1].trim(),
        isin: leftMatch[2].toUpperCase(),
        qty: num(leftMatch[3]),
      });
      continue;
    }

    // Right table page 3-4: "avgBuy   buyValue   closingPrice   closingValue   pnl"
    const rightMatch = line.match(/^([0-9,]+(?:\.[0-9]+)?)\s+([0-9,]+(?:\.[0-9]+)?)\s+([0-9,]+(?:\.[0-9]+)?)\s+([0-9,]+(?:\.[0-9]+)?)\s+(-?[0-9,]+(?:\.[0-9]+)?)$/);
    if (rightMatch) {
      rightRows.push({
        avg_cost: num(rightMatch[1]),
        buy_value: num(rightMatch[2]),
        closing_price: num(rightMatch[3]),
      });
    }
  }

  if (inlineRows.length > 0 && leftRows.length === 0) {
    return inlineRows.filter((r) => r.symbol && r.qty > 0 && r.avg_cost > 0);
  }

  const holdings = [];
  for (let i = 0; i < leftRows.length; i += 1) {
    const l = leftRows[i];
    const r = rightRows[i] || {};
    const avgCost = r.avg_cost > 0 ? r.avg_cost : (r.buy_value && l.qty ? r.buy_value / l.qty : 0);
    const sym = resolveSymbol({ isin: l.isin, name: l.name });
    if (sym && l.qty > 0 && avgCost > 0) {
      holdings.push({
        symbol: sym,
        name: l.name,
        isin: l.isin,
        qty: l.qty,
        avg_cost: Math.round(avgCost * 100) / 100,
        closing_price: r.closing_price || null,
      });
    }
  }
  return holdings;
}

function normalizeTabularRows(records) {
  const holdingsMap = new Map();
  for (const row of records) {
    const norm = {};
    for (const [k, v] of Object.entries(row)) {
      norm[String(k).toLowerCase().trim()] = v;
    }
    const sym = resolveSymbol({
      isin: norm.isin,
      symbol: norm.symbol || norm['stock symbol'] || norm.ticker || norm.scrip,
      name: norm['stock name'] || norm.name || norm.company,
    });
    const qty = num(norm.qty ?? norm.quantity ?? norm.shares ?? norm['net qty']);
    let price = num(norm.avg_cost ?? norm['avg cost'] ?? norm['average buy price'] ?? norm['buy price'] ?? norm.price ?? norm.avg);
    if (!price && qty > 0) {
      const buyVal = num(norm['buy value'] ?? norm['invested value']);
      if (buyVal > 0) price = buyVal / qty;
    }
    const side = String(norm.side || norm.type || 'BUY').toUpperCase();
    if (!sym || qty <= 0 || price <= 0) continue;

    const cur = holdingsMap.get(sym) || { symbol: sym, qty: 0, costSum: 0, buy_date: norm.date || null };
    if (side === 'SELL') {
      const nextQty = Math.max(0, cur.qty - qty);
      cur.costSum = nextQty > 0 && cur.qty > 0 ? nextQty * (cur.costSum / cur.qty) : 0;
      cur.qty = nextQty;
    } else {
      cur.qty += qty;
      cur.costSum += qty * price;
    }
    holdingsMap.set(sym, cur);
  }

  return [...holdingsMap.values()]
    .filter((h) => h.qty > 0)
    .map((h) => ({
      symbol: h.symbol,
      qty: h.qty,
      avg_cost: Math.round((h.costSum / h.qty) * 100) / 100,
      buy_date: h.buy_date,
    }));
}

function parseExcelBuffer(buffer) {
  const wb = XLSX.read(buffer, { type: 'buffer' });
  const sheet = wb.Sheets[wb.SheetNames[0]];
  const matrix = XLSX.utils.sheet_to_json(sheet, { header: 1, defval: '' });
  let headerIdx = 0;
  for (let i = 0; i < Math.min(matrix.length, 30); i += 1) {
    const rowStr = matrix[i].map((c) => String(c).toLowerCase()).join(' ');
    if ((rowStr.includes('stock name') || rowStr.includes('symbol') || rowStr.includes('isin')) && rowStr.includes('quantity')) {
      headerIdx = i;
      break;
    }
  }
  const headers = matrix[headerIdx].map((h) => String(h || '').trim());
  const records = [];
  for (let i = headerIdx + 1; i < matrix.length; i += 1) {
    const cells = matrix[i];
    if (!cells || cells.every((c) => String(c).trim() === '')) continue;
    const obj = {};
    headers.forEach((h, idx) => {
      if (h) obj[h] = cells[idx];
    });
    records.push(obj);
  }
  return normalizeTabularRows(records);
}

async function parsePortfolioStatement(buffer, filename = '') {
  const ext = String(filename || '').toLowerCase().split('.').pop();
  if (ext === 'pdf') {
    const parser = new PDFParse({ data: buffer });
    try {
      const out = await parser.getText();
      return parseGrowwPdfText(out.text);
    } finally {
      await parser.destroy().catch(() => {});
    }
  }
  if (ext === 'xlsx' || ext === 'xls') {
    return parseExcelBuffer(buffer);
  }
  const records = parse(buffer.toString('utf8'), { columns: true, skip_empty_lines: true, trim: true });
  return normalizeTabularRows(records);
}

module.exports = {
  ISIN_TO_SYMBOL_MAP,
  parsePortfolioStatement,
  parseGrowwPdfText,
};
