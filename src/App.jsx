import React, { useCallback, useEffect, useState } from 'react';
import { getAlerts, getOverview } from './v3Api.js';
import V3Shell from './components/v3/V3Shell.jsx';
import CommandCentre from './components/v3/CommandCentre.jsx';
import StockDiscovery from './components/v3/StockDiscovery.jsx';
import StockResearch from './components/v3/StockResearch.jsx';
import { EventStudyWorkspace, MarketIntelligence } from './components/v3/IntelligenceAndEvents.jsx';
import PortfolioWorkbench from './components/v3/PortfolioWorkbench.jsx';
import StrategyLab from './components/v3/StrategyLab.jsx';
import {
  AlertsCentre,
  ResearchLibrary,
  SettingsView,
  SystemHealth,
} from './components/v3/OperationsViews.jsx';

function parseRoute(pathname) {
  const clean = (pathname || '/').replace(/\/+$/, '') || '/';
  if (clean === '/' || clean === '/app') return { key: 'app' };
  if (clean === '/discover') return { key: 'discover' };
  if (clean.startsWith('/stocks/')) {
    const sym = decodeURIComponent(clean.slice('/stocks/'.length)).split('/')[0] || 'RELIANCE';
    return { key: 'stock', symbol: sym.toUpperCase() };
  }
  if (clean === '/intelligence') return { key: 'intelligence' };
  if (clean.startsWith('/events/')) {
    const eventId = decodeURIComponent(clean.slice('/events/'.length)).split('/')[0] || 'latest';
    return { key: 'events', eventId };
  }
  if (clean === '/portfolio') return { key: 'portfolio' };
  if (clean === '/strategies') return { key: 'strategies' };
  if (clean === '/alerts') return { key: 'alerts' };
  if (clean === '/research') return { key: 'research' };
  if (clean === '/system') return { key: 'system' };
  if (clean === '/settings') return { key: 'settings' };
  return { key: 'app' };
}

export default function App() {
  const [path, setPath] = useState(() => window.location.pathname || '/app');
  const [theme, setTheme] = useState('light');
  const [density, setDensity] = useState('readable');
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [overviewEnvelope, setOverviewEnvelope] = useState(null);
  const [overviewLoading, setOverviewLoading] = useState(true);
  const [unreadAlerts, setUnreadAlerts] = useState(0);
  const [drawerContent, setDrawerContent] = useState(null);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
  }, [theme]);

  useEffect(() => {
    document.documentElement.setAttribute('data-density', density);
  }, [density]);

  useEffect(() => {
    const onPop = () => setPath(window.location.pathname || '/app');
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  const refreshOverview = useCallback(() => {
    setOverviewLoading(true);
    getOverview()
      .then((res) => setOverviewEnvelope(res))
      .catch(() => setOverviewEnvelope(null))
      .finally(() => setOverviewLoading(false));
  }, []);

  const refreshUnreadAlerts = useCallback(() => {
    getAlerts()
      .then((res) => {
        const count = (res?.payload?.alerts || []).filter((a) => a.state === 'UNREAD').length;
        setUnreadAlerts(count);
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    refreshOverview();
    refreshUnreadAlerts();
  }, [refreshOverview, refreshUnreadAlerts]);

  const navigate = useCallback((nextPath) => {
    const normalized = nextPath === '/' ? '/app' : nextPath;
    if (window.location.pathname !== normalized) {
      window.history.pushState({}, '', normalized);
    }
    setPath(normalized);
    setDrawerContent(null);
    window.scrollTo(0, 0);
  }, []);

  const inspectStock = useCallback((rowOrSymbol) => {
    if (!rowOrSymbol) return;
    if (typeof rowOrSymbol === 'string') {
      navigate(`/stocks/${encodeURIComponent(rowOrSymbol)}`);
      return;
    }
    const row = rowOrSymbol;
    setDrawerContent(
      <div>
        <h3 style={{ marginTop: 0 }}>{row.symbol} {row.name ? `— ${row.name}` : ''}</h3>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, marginBottom: 12 }}>
          <div><span className="v3-muted">Price:</span> <strong className="num">₹{row.close ?? '—'}</strong></div>
          <div><span className="v3-muted">Score:</span> <strong className="num">{row.score ?? '—'}</strong></div>
          <div><span className="v3-muted">Setup:</span> <strong>{row.setup || row.flags || '—'}</strong></div>
          <div><span className="v3-muted">6M Return:</span> <strong className="num">{row.r6_pct != null ? `${row.r6_pct}%` : '—'}</strong></div>
          {row.entry != null && <div><span className="v3-muted">Entry:</span> <strong className="num">₹{row.entry}</strong></div>}
          {row.stop != null && <div><span className="v3-muted">Stop Loss:</span> <strong className="num">₹{row.stop}</strong></div>}
          {row.t1 != null && <div><span className="v3-muted">Target 1:</span> <strong className="num">₹{row.t1}</strong></div>}
        </div>
        {row.reasons && (
          <p style={{ fontSize: '0.86rem', color: 'var(--text-secondary)' }}>{row.reasons}</p>
        )}
        <button
          type="button"
          className="v3-btn primary"
          onClick={() => navigate(`/stocks/${encodeURIComponent(row.symbol)}`)}
        >
          Open Full Chart &amp; Trade Plan →
        </button>
      </div>
    );
  }, [navigate]);

  const inspectEvent = useCallback((evOrId) => {
    if (!evOrId) return;
    if (typeof evOrId === 'string') {
      navigate(`/events/${encodeURIComponent(evOrId)}`);
      return;
    }
    setDrawerContent(
      <div>
        <h3 style={{ marginTop: 0 }}>{evOrId.symbol} — {evOrId.event_type}</h3>
        <p style={{ fontSize: '0.86rem', color: 'var(--text-secondary)' }}>{evOrId.why_relevant || evOrId.summary}</p>
        <button
          type="button"
          className="v3-btn primary"
          onClick={() => navigate(`/events/${encodeURIComponent(evOrId.event_id)}`)}
        >
          Open Event Details →
        </button>
      </div>
    );
  }, [navigate]);

  const route = parseRoute(path);

  let view = null;
  if (route.key === 'app') {
    view = (
      <CommandCentre
        envelope={overviewEnvelope}
        loading={overviewLoading}
        onRefresh={refreshOverview}
        navigate={navigate}
        onInspectStock={inspectStock}
        onInspectEvent={inspectEvent}
        showAdvanced={showAdvanced}
      />
    );
  } else if (route.key === 'discover') {
    view = <StockDiscovery navigate={navigate} onInspectStock={inspectStock} showAdvanced={showAdvanced} />;
  } else if (route.key === 'stock') {
    view = <StockResearch symbol={route.symbol} navigate={navigate} showAdvanced={showAdvanced} />;
  } else if (route.key === 'intelligence') {
    view = <MarketIntelligence navigate={navigate} onInspectEvent={inspectEvent} />;
  } else if (route.key === 'events') {
    view = <EventStudyWorkspace eventId={route.eventId} navigate={navigate} />;
  } else if (route.key === 'portfolio') {
    view = <PortfolioWorkbench navigate={navigate} showAdvanced={showAdvanced} />;
  } else if (route.key === 'strategies') {
    view = <StrategyLab navigate={navigate} />;
  } else if (route.key === 'alerts') {
    view = <AlertsCentre navigate={navigate} onAlertsChanged={setUnreadAlerts} />;
  } else if (route.key === 'research') {
    view = <ResearchLibrary navigate={navigate} />;
  } else if (route.key === 'system') {
    view = <SystemHealth navigate={navigate} />;
  } else if (route.key === 'settings') {
    view = (
      <SettingsView
        theme={theme}
        onToggleTheme={() => setTheme((t) => (t === 'light' ? 'dark' : 'light'))}
        density={density}
        onToggleDensity={() => setDensity((d) => (d === 'compact' ? 'readable' : 'compact'))}
        showAdvanced={showAdvanced}
        onToggleAdvanced={() => setShowAdvanced((v) => !v)}
      />
    );
  }

  return (
    <V3Shell
      activeRouteKey={route.key}
      navigate={navigate}
      envelope={overviewEnvelope}
      unreadAlerts={unreadAlerts}
      theme={theme}
      onToggleTheme={() => setTheme((t) => (t === 'light' ? 'dark' : 'light'))}
      showAdvanced={showAdvanced}
      onToggleAdvanced={() => setShowAdvanced((v) => !v)}
      drawerContent={drawerContent}
      onCloseDrawer={() => setDrawerContent(null)}
    >
      {view}
    </V3Shell>
  );
}
