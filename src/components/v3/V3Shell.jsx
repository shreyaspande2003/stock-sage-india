import React, { useState } from 'react';
import { DataStatusPill } from './Primitives.jsx';

export const PRIMARY_NAV_ITEMS = [
  { key: 'app', path: '/app', label: 'Dashboard', icon: '◈' },
  { key: 'discover', path: '/discover', label: 'Top Picks', icon: '⌕' },
  { key: 'stock', path: '/stocks/RELIANCE', label: 'Stock Research', icon: '▥' },
  { key: 'portfolio', path: '/portfolio', label: 'My Portfolio', icon: '▤' },
  { key: 'settings', path: '/settings', label: 'Settings', icon: '☰' },
];

export const ADVANCED_NAV_ITEMS = [
  { key: 'intelligence', path: '/intelligence', label: 'Market News & Events', icon: '◆' },
  { key: 'events', path: '/events/latest', label: 'Event Studies', icon: '⏱' },
  { key: 'strategies', path: '/strategies', label: 'Strategy Lab', icon: 'λ' },
  { key: 'alerts', path: '/alerts', label: 'Alerts', icon: '⚑' },
  { key: 'research', path: '/research', label: 'Research Notes', icon: '✎' },
  { key: 'system', path: '/system', label: 'System Health', icon: '⚙' },
];

export default function V3Shell({
  activeRouteKey,
  navigate,
  envelope,
  unreadAlerts = 0,
  theme,
  onToggleTheme,
  showAdvanced = false,
  onToggleAdvanced,
  drawerContent,
  onCloseDrawer,
  children,
}) {
  const [collapsed, setCollapsed] = useState(false);
  const [searchInput, setSearchInput] = useState('');

  const visibleNav = showAdvanced
    ? [...PRIMARY_NAV_ITEMS.slice(0, 4), ...ADVANCED_NAV_ITEMS, PRIMARY_NAV_ITEMS[4]]
    : PRIMARY_NAV_ITEMS;

  const handleSearchSubmit = (e) => {
    e.preventDefault();
    const q = searchInput.trim().toUpperCase();
    if (!q) return;
    if (q.startsWith('CA-')) {
      navigate(`/events/${encodeURIComponent(q)}`);
    } else {
      navigate(`/stocks/${encodeURIComponent(q)}`);
    }
    setSearchInput('');
  };

  return (
    <div className="v3-shell">
      <aside className={`v3-sidebar ${collapsed ? 'collapsed' : ''}`} aria-label="Primary navigation">
        <div className="v3-brand">
          {!collapsed && <span>StockSage India</span>}
          <button
            type="button"
            className="v3-btn"
            style={{ background: 'transparent', color: '#cbd5e1', borderColor: '#334155', padding: '3px 7px' }}
            onClick={() => setCollapsed((v) => !v)}
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          >
            {collapsed ? '→' : '←'}
          </button>
        </div>

        <nav className="v3-nav-list">
          {visibleNav.map((item) => (
            <button
              key={item.key}
              type="button"
              className={`v3-nav-btn ${activeRouteKey === item.key ? 'active' : ''}`}
              onClick={() => navigate(item.path)}
              title={item.label}
            >
              <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <span aria-hidden="true">{item.icon}</span>
                <span className="v3-nav-label">{item.label}</span>
              </span>
              {item.key === 'alerts' && unreadAlerts > 0 && !collapsed && (
                <span className="v3-pill fail num">{unreadAlerts}</span>
              )}
            </button>
          ))}
        </nav>

        {!collapsed && onToggleAdvanced && (
          <div style={{ padding: '10px 12px', borderTop: '1px solid var(--nav-border)' }}>
            <button
              type="button"
              className="v3-nav-btn"
              style={{ fontSize: '0.78rem', opacity: 0.9 }}
              onClick={onToggleAdvanced}
            >
              <span>{showAdvanced ? '▾ Hide Quant Tools' : '▸ Advanced Quant Tools'}</span>
            </button>
          </div>
        )}
      </aside>

      <div className="v3-main-col">
        <header className="v3-topbar">
          <form onSubmit={handleSearchSubmit} className="v3-topbar-group" role="search">
            <input
              type="search"
              className="v3-search-input"
              placeholder="Search any NSE stock (e.g. RELIANCE, CUPID, TCS)..."
              aria-label="Global stock search"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
            />
            <button type="submit" className="v3-btn primary">Search</button>
          </form>

          <div className="v3-topbar-group">
            <span className="v3-muted">
              Updated: <strong className="num">{envelope?.as_of ? envelope.as_of.slice(0, 10) : '—'}</strong>
            </span>
            <DataStatusPill state={envelope?.status || 'UNAVAILABLE'} />
            <button type="button" className="v3-btn" onClick={onToggleTheme}>
              {theme === 'light' ? 'Dark Mode' : 'Light Mode'}
            </button>
          </div>
        </header>

        <main className="v3-content">{children}</main>
      </div>

      {drawerContent && (
        <div className="v3-drawer-backdrop" onClick={onCloseDrawer} role="dialog" aria-modal="true">
          <div className="v3-drawer" onClick={(e) => e.stopPropagation()}>
            <div className="v3-card-head">
              <strong>Quick Stock Summary</strong>
              <button type="button" className="v3-btn" onClick={onCloseDrawer}>Close ✕</button>
            </div>
            {drawerContent}
          </div>
        </div>
      )}
    </div>
  );
}
