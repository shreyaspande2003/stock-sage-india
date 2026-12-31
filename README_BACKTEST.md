# Backtest, forward test & daily workflow

## Daily workflow (≈5 minutes)
1. After 16:35 IST run `npm run eod-scan` (or cron it: `35 16 * * 1-5 TZ=Asia/Kolkata npm run eod-scan`).
   It scans the universe, logs every signal *before the next open*, resolves earlier signals, and prints/sends an **order sheet**
   (order type, skip-above price, stop, T1/T2, quantity at 1% risk). Set `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` for phone alerts.
2. Commit `data/signals_chain.ndjson` to git (tamper-evidence).
3. Next morning place only the orders on the sheet. Skip anything that opens above its skip-above price. Journal what you actually did.

## Before any real money
1. `npm run backtest -- --years 5 --baseline-runs 100` on real data (first run downloads and caches to `data/ohlcv/`).
   Do not trade unless the **EDGE CHECKLIST** is all green *and then* the forward log agrees.
2. Paper-trade until the forward log shows **100+ closed signals** (`GET /api/analysis/signals-audit`). Compare to the backtest.
3. If you go live: start small, keep the 1% risk / 6% heat / drawdown breaker rules, and write a kill criterion in advance.

## What was wrong with the old backtest
| Problem | Fix |
|---|---|
| Fell back to hand-built uptrending synthetic data when Yahoo failed, then printed "edge confirmed" | No fallback. Missing data = hard error. Banner prints the data source; synthetic fixtures are detected and voided |
| Ignored the playbook's stops/targets (hard-coded 1.8/3.0/5.5 ATR) | Tests the live playbook levels via `services/signalPipeline.cjs` (shared with the scanner) |
| Relative-strength factor (20 pts of the score) was cosmetic: real RS was injected *after* scoring | RS is passed into `calculateIndicators(…, {rsScore})`, so it now drives score and trade decisions (live + backtest) |
| STT on sells only | Delivery STT on both sides |
| Upper-circuit veto compared a number to a date string (NaN → never fired) | Fixed + regression test |
| Partial exits counted as separate trades; R-multiples excluded costs | One record per position; R = net P&L / initial risk |
| Random baseline: single unseeded run, fake 2% ATR, different exits | 100 seeded runs, same sizing/regime/exits/costs, only entry selection random |
| Hand-picked hindsight universe, 2 years | Universe 200, 5y default, in/out-of-sample split, Nifty benchmark, survivorship warning |
| Click-triggered "immutable" log with live intraday prices | EOD job logs; hash chain in a git-committable file |

## Known limitations (still true)
- Universe is today's liquid leaders → survivorship bias. Earnings-date skips and ASM/GSM/T2T lists are not modelled.
- Yahoo daily data is unofficial and not corporate-action perfect. NSE bhavcopy would be better.
- Regime in the backtest uses NIFTY EMAs only; the live dashboard also blends VIX/breadth.
- Taxes are approximated (flat rate on net positive P&L).
- `xlsx@0.18.5` (portfolio upload) has known advisories and no npm fix: run
  `npm i https://cdn.sheetjs.com/xlsx-0.20.3/xlsx-0.20.3.tgz` (SheetJS's own patched distribution) and re-run your portfolio upload.

## Tests
`npm test` — trade-engine rules (gap-through-stop, same-bar stop-first, circuit vetoes, STT both sides, R net of costs) and causality
(signals/regime at T ignore every later bar). `npm run backtest:smoke` exercises the whole backtester on a *random-walk fixture*
(plumbing check only; the report is flagged invalid by design).
