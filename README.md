# StockSage India (`v2.0.0`)

Dual-track repository containing:
1. **Web Application (Render / Node + Vite React)** — `package.json`, [`server/`](server/), [`src/App.jsx`](src/App.jsx)
2. **StockSage 2 Quantitative Portfolio & Validation Engine (Python 3.12)** — [`pyproject.toml`](pyproject.toml), [`config/`](config/), [`src/stocksage/`](src/stocksage/), [`tests/`](tests/)

## Implemented Architecture (Phases 0 & 1)
- **Typed Config & Provenance** ([`config/`](config/), [`src/stocksage/config.py`](src/stocksage/config.py)): Pydantic v2 strict validation + deterministic SHA-256 `canonical_hash()`.
- **Parquet + DuckDB Data Lake & SQLite Ledger** ([`src/stocksage/data/`](src/stocksage/data/)): Canonical 13-table data model (`bars_raw`, `corp_actions`, `bars_adj`, `index_levels`, `universe_pit`, `signals`, `regime`, `order_sheet`, `fills`, `tax_lots`, `nav_daily`, `runs`, `ledger_chain`).
- **Ingest & Corporate Actions** ([`src/stocksage/ingest/`](src/stocksage/ingest/)): SHA-256 immutable raw archive + `data/manual_drop/`, NSE UDiFF CM + legacy bhavcopy parsers, NSE corporate-actions parser, backward adjustment engine, daily NSE index CSV parser, and second-source close cross-check.
- **Fail-Closed Quality Gate** ([`src/stocksage/quality/checks.py`](src/stocksage/quality/checks.py)): Freshness, 99% universe coverage, OHLC/volume sanity, corporate-action-reconciled `40%` jump guard, and `1%` cross-check.
- **Shared Execution, Costs & FIFO Tax Lots** ([`src/stocksage/execution/`](src/stocksage/execution/), [`src/stocksage/portfolio/tax_lots.py`](src/stocksage/portfolio/tax_lots.py)): Next-open circuit-lock simulator, square-root impact (`min(150, 10 + 100 * sqrt(v/m))`), FY2026-27 delivery STT (`0.1%` buy/sell), stamp duty, exchange, SEBI, GST, per-scrip-day DP, and Indian FIFO STCG/LTCG + set-off + 4% cess.
- **Point-in-Time Universe, Momentum & Regime** ([`src/stocksage/universe/`](src/stocksage/universe/), [`src/stocksage/signals/`](src/stocksage/signals/)): Survivorship-bias-free top-300 pool, winsorised risk-adjusted `6m+12m` momentum, Nifty 500 `±2%` SMA200 + breadth exposure ladder, drawdown ladder & kill switch, tax-deferral & sector caps.
- **Research Backtester & Baselines** ([`src/stocksage/research/`](src/stocksage/research/)): Strictly causal event-driven backtester, passive TRI & 200-SMA hurdles, monthly-persistent random-rank portfolios, DSR, CSCV PBO, monthly block bootstrap, and noise/planted-momentum checker tests.

## Quickstart

### Web App (Render / Node.js)
```bash
npm install --include=dev
npm run build
npm test
npm start
```

### StockSage 2 Quantitative Engine (Python 3.12)
```bash
uv sync --python 3.12
uv run pytest -v
uv run ruff check src tests

# CLI operations
uv run stocksage --help
uv run stocksage backfill --start 2026-12-01 --end 2026-12-31
uv run stocksage nightly --date 2026-12-31
uv run stocksage preview --date 2026-12-31
uv run stocksage weekly --date 2026-12-31
uv run stocksage verify-chain
```
