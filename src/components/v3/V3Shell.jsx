import React, { useState } from 'react';
import { DataStatusPill } from './Primitives.jsx';

export const V3_NAV_ITEMS = [
  { key: 'app', path: '/app', label: 'Command Centre', icon: '⌘' },
  { key: 'discover', path: '/discover', label: 'Stock Discovery', icon: '⌕' },
  { key: 'stock', path: '/stocks/TCS', label: 'Stock Research', icon: '▥' },
  { key: 'intelligence', path: '/intelligence', label: 'Market Intelligence', icon: '◈' },
  { key: 'events', path: '/events/latest', label: 'Event Studies', icon: '⏱' },
  { key: 'portfolio', path: '/portfolio', label: 'My Portfolio', icon: '▤' },
  { key: 'strategies', path: '/strategies', label: 'Strategy Lab', icon: 'λ' },
  { key: 'alerts', path: '/alerts', label: 'Alerts Centre', icon: '⚑' },
  { key: 'research', path: '/research', label: 'Research Library', icon: '✎' },
  { key: 'system', path: '/system', label: 'System Health', icon: '⚙' },
  { key: 'settings', path: '/settings', label: 'Settings', icon: '☰' },
];

export default function V3Shell({
  activeRouteKey,
  navigate,
  envelope,
  unreadAlerts = 0,
  theme,
  onToggleTheme,
  density,
  onToggleDensity,
  drawerContent,
  onCloseDrawer,
  children,
}) {
  const [collapsed, setCollapsed] = useState(false);
  const [searchInput, setSearchInput] = useState('');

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
          {!collapsed && <span>StockSage 3</span>}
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
          {V3_NAV_ITEMS.map((item) => (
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
      </aside>

      <div className="v3-main-col">
        <header className="v3-topbar">
          <form onSubmit={handleSearchSubmit} className="v3-topbar-group" role="search">
            <input
              type="search"
              className="v3-search-input"
              placeholder="Jump to ticker (TCS) or Event ID..."
              aria-label="Global stock or event search"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
            />
            <button type="submit" className="v3-btn primary">Go</button>
          </form>

          <div className="v3-topbar-group">
            <span className="v3-muted">
              As-of: <strong className="num">{envelope?.as_of ? envelope.as_of.slice(0, 10) : 'UNAVAILABLE'}</strong>
            </span>
            <DataStatusPill state={envelope?.status || 'UNAVAILABLE'} />
            <DataStatusPill
              state={envelope?.data_quality?.state || 'NO_TRADE'}
              label={`Gate: ${envelope?.data_quality?.state || 'NO_TRADE'}`}
            />
            <button type="button" className="v3-btn" onClick={() => navigate('/alerts')}>
              Alerts ({unreadAlerts})
            </button>
            <button type="button" className="v3-btn" onClick={onToggleDensity}>
              {density === 'compact' ? 'Readable' : 'Compact'}
            </button>
            <button type="button" className="v3-btn" onClick={onToggleTheme}>
              {theme === 'light' ? 'Dark Slate' : 'Light Research'}
            </button>
          </div>
        </header>

        <main className="v3-content">{children}</main>
      </div>

      {drawerContent && (
        <div className="v3-drawer-backdrop" onClick={onCloseDrawer} role="dialog" aria-modal="true">
          <div className="v3-drawer" onClick={(e) => e.stopPropagation()}>
            <div className="v3-card-head">
              <strong>Quick Inspector</strong>
              <button type="button" className="v3-btn" onClick={onCloseDrawer}>Close ✕</button>
            </div>
            {drawerContent}
          </div>
        </div>
      )}
    </div>
  );
}
