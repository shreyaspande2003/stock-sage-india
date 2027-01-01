// Centralized StockSage 3 client for /api/v3/* (keys stay server-side; session token stays in memory).

let operatorToken = '';

export function setOperatorToken(token) {
  operatorToken = String(token || '').trim();
}

export function getOperatorToken() {
  return operatorToken;
}

async function v3Fetch(path, options = {}) {
  const { method = 'GET', body, headers = {}, signal } = options;
  const reqHeaders = { ...headers };
  if (operatorToken) {
    reqHeaders.Authorization = `Bearer ${operatorToken}`;
  }
  const config = { method, headers: reqHeaders, signal };
  if (body instanceof FormData) {
    config.body = body;
  } else if (body !== undefined) {
    reqHeaders['Content-Type'] = 'application/json';
    config.body = JSON.stringify(body);
  }
  const res = await fetch(`/api/v3${path}`, config);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.error || `Request failed (${res.status})`);
    err.status = res.status;
    throw err;
  }
  return data;
}

export const getAuthStatus = () => v3Fetch('/system/auth-status');
export const getOverview = () => v3Fetch('/overview');
export const getRegime = () => v3Fetch('/market/regime');
export const getDiscover = (params = {}) => {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== '') q.set(k, String(v));
  }
  return v3Fetch(`/discover?${q.toString()}`);
};
export const getStockSnapshot = (symbol) => v3Fetch(`/stocks/${encodeURIComponent(symbol)}/snapshot`);
export const runDeepStockAnalysis = (symbol) =>
  v3Fetch(`/stocks/${encodeURIComponent(symbol)}/deep-analyze`, { method: 'POST' });
export const getEventStudy = (eventId) => v3Fetch(`/events/${encodeURIComponent(eventId)}/study`);
export const getIntelligenceFeed = () => v3Fetch('/intelligence/feed');
export const getPortfolioSummary = (mode = 'investor') =>
  v3Fetch(`/portfolio/summary?mode=${encodeURIComponent(mode)}`);
export const importPortfolioFills = (file) => {
  const fd = new FormData();
  fd.append('fills', file);
  return v3Fetch('/portfolio/import', { method: 'POST', body: fd });
};
export const runPortfolioScenario = (marketShockPct) =>
  v3Fetch('/portfolio/scenario', { method: 'POST', body: { market_shock_pct: marketShockPct } });
export const getStrategies = () => v3Fetch('/strategies');
export const launchBacktest = (nTop = 20) =>
  v3Fetch('/backtests', { method: 'POST', body: { n_top: nTop } });
export const getSystemHealth = () => v3Fetch('/system/health');
export const getAlerts = () => v3Fetch('/alerts');
export const updateAlertState = (alertId, state) =>
  v3Fetch(`/alerts/${encodeURIComponent(alertId)}/state`, { method: 'POST', body: { state } });
export const getResearchNotes = () => v3Fetch('/research/notes');
export const saveResearchNote = (note) => v3Fetch('/research/notes', { method: 'POST', body: note });
