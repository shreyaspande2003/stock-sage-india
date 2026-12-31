# StockSage India: Systematic Quant & Risk Architecture Specification
## Complete System Design Document (HLD, LLD, Execution Realism & Risk Protocols)

**Version:** 3.1.0  
**Target Market:** Indian Equities (NSE Multi-Cap Liquid Universe)  
**Primary Horizon:** Systematic Swing Trading (2 to 15 trading sessions)  
**Execution Paradigm:** 100% Deterministic Mathematical Core + Zero-Lookahead Anti-Repaint Invariance + Immutable Live Forward Audit Trail + Optional LLM Synthesis  
**Status:** Audit Verified & Risk Hardened (Tier 1 & Tier 2 Compliant)

---

## 1. Executive Summary & Design Philosophy

**StockSage India** is a systematic swing trading research engine designed for the Indian equity market (NSE). 

Most quantitative and algorithmic platforms fail before risking real capital due to three fatal flaws:
1. **Unrealistic Backtest Assumptions:** Assuming fills at exact stop levels during gap-downs, resolving same-bar stop/target collisions in favor of targets, ignoring Indian transaction friction (STT, DP charges, GST, stamp duty), and testing fractional shares on micro-capital accounts.
2. **Lookahead & Repaint Traps:** Evaluating multi-timeframe weekly indicators using incomplete in-progress weekly bars that mutate mid-week, leaking future price information into historical signals.
3. **Overfitting & Uncapped Leverage:** Sizing trades using unconstrained Kelly formulas based on small sample sizes without hard portfolio-level heat caps or drawdown circuit breakers.

StockSage v3.1 enforces a strict **Zero-Optimism Quant Standard**:
* **Real execution assumptions:** Open fills on gap-through-stops, stop-loss priority on same-bar collisions, upper-circuit order vetoes, and full Indian regulatory cost deductions.
* **Anti-repaint invariance:** Multi-timeframe confluence indicators evaluate exclusively on completed weekly bars, verified by automated truncation tests.
* **Hard portfolio risk caps:** Hard 1.0% equity risk ceiling per trade, 6.0% maximum portfolio heat, and an automated 2-tier drawdown circuit breaker.
* **Immutable live audit log:** Signals are SHA-256 fingerprinted at EOD before market opens and tracked forward with uneditable resolution logs.
* **Honest labeling:** Scores are rankings of rule-based setups. They have **not** been calibrated to hit-rates; do not read 80/100 as an 80% (or any fixed) probability.

---

## 2. Core Architectural Invariants

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                               CORE SYSTEM INVARIANTS (V3.1)                            │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ 1. Zero Lookahead Invariance: Slicing at Date T strictly reproduces signals at Date T  │
│ 2. Completed Weekly MTF: Only completed weekly candles are used for weekly indicators  │
│ 3. Gap-Through-Stop Execution: Opens below stop fill at Open, never at Stop            │
│ 4. Same-Bar Worst-Case Rule: Stop loss always takes precedence over Target 1           │
│ 5. Full Indian Friction: Net returns subtract STT, Brokerage, GST, Stamp, & DP ₹15.93  │
│ 6. Hard Risk Ceiling: Maximum 1.0% of total equity at risk per trade (strictly caps Kelly)│
│ 7. Portfolio Heat Budget: Total cumulative risk across all open positions ≤ 6.0%       │
│ 8. Drawdown Circuit Breaker: Cut sizes by 50% at -5% drawdown; Freeze entries at -10%  │
│ 9. Volatility-Scaled Targets: Targets scale to stock ATR and structure, not flat 10%  │
│ 10. Tamper-Proof Audit: All live signals hashed with SHA-256 before market opens      │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 3. High-Level Design (HLD)

```mermaid
graph TD
    subgraph Data & Universe Layer
        NSE[NSE Bhavcopy & Real-Time Feeds] --> Filter[Universe Filter: Turnover >= 5Cr, Non-ASM/GSM]
        Filter --> Cache[Deterministic In-Memory / SQLite Cache]
        News[Market Catalysts & Wire] --> Cache
    end

    subgraph Deterministic Quant Engine V3.1
        Cache --> DailyTA[Daily Technical Analysis: 6 Factors]
        Cache --> WeeklyMTF[Completed Weekly MTF Engine: Zero-Repaint]
        Cache --> Regime[Macro Regime Engine: NIFTY 50 + VIX Breadth]
        Cache --> RS[Mansfield Relative Strength vs NIFTY 50]

        DailyTA --> Setup[Swing Playbook: ATR-Scaled Levels]
        WeeklyMTF --> Setup
        Regime --> Setup
        RS --> Setup

        Setup --> Score[Calibrated Probability Scoring: 0-100]
        Score --> RiskMgr[Portfolio Risk Manager & Position Sizing]
    end

    subgraph Portfolio Risk & Execution Layer
        RiskMgr --> Kelly[Half-Kelly Sizer with Volatility Adjust]
        Kelly --> Caps[Hard 1% Equity Cap & 6% Heat Limit]
        Caps --> Circuit[Drawdown Circuit Breaker: -5% / -10%]
        Circuit --> IntShares[Integer Shares Calculator]
    end

    subgraph Verification & Trust Infrastructure
        IntShares --> AuditLog[Immutable Signal Logger: SHA-256 Fingerprint]
        AuditLog --> ForwardTrack[Forward Outcome Resolver: Real Execution Rules]
        AuditLog --> BacktestHarness[Event-Driven Backtest & Monte Carlo Permutation]
    end
```

---

## 4. Realistic Indian Execution & Friction Model

Backtests and forward tracking in StockSage v3.1 model exact Indian institutional friction:

### A. Regulatory & Brokerage Cost Formulas
$$\text{Cost}_{\text{Buy}} = \text{Brokerage} + \text{Exchange Fee} + \text{GST} + \text{STT} + \text{Stamp Duty}$$
$$\text{Cost}_{\text{Sell}} = \text{Brokerage} + \text{Exchange Fee} + \text{GST} + \text{STT} + \text{DP Charges}$$
Short-term capital gains tax is reported separately in backtest output (rate in `v2_config.json`; verify the current rate).

* **Brokerage:** $\min(0.05\% \times \text{Trade Value}, ₹20)$ per executed order.
* **Exchange Turnover Fee (NSE):** $0.00345\%$ of trade value.
* **Goods & Services Tax (GST):** $18.0\%$ on $(\text{Brokerage} + \text{Exchange Turnover Fee})$.
* **Securities Transaction Tax (STT Delivery):** $0.10\%$ on **both** buy and sell turnover value (earlier versions of this doc and the code charged sell-side only).
* **Stamp Duty (Delivery):** $0.015\%$ on buy turnover value.
* **Depository Participant (DP) Charges:** Flat $₹15.93$ per sell execution (NSDL/CDSL + broker fee).
* **Execution Slippage:** $0.15\%$ per side ($0.30\%$ round-trip).

### B. Execution Realism State Machine

```
                   ┌───────────────────────────────────┐
                   │        Order Triggered at T       │
                   └─────────────────┬─────────────────┘
                                     │
                    Is Tomorrow Open Upper Circuit?
                     [ Open == High == Low && +4.9% ]
                                ┌────┴────┐
                                │         │
                             YES│         │NO
                                ▼         ▼
                        [REJECT ORDER]  [FILL AT OPEN + SLIPPAGE]
                       Unfillable Order  (Integer Shares Only)
                                                  │
                                                  ▼
                                      ┌───────────────────────┐
                                      │   Intraday Bar at T+N │
                                      └───────────┬───────────┘
                                                  │
                                      Did Low <= Stop AND High >= T1?
                                          (Same-Bar Collision)
                                          ┌───────┴───────┐
                                          │               │
                                       YES│               │NO
                                          ▼               ▼
                                 [STOP LOSS FIRST]   Check Normal
                                 (Worst-case fills)  Stop vs Target
                                          │               │
                            Did Open <= Stop? (Gap Down)  │
                                   ┌──────┴──────┐        │
                                YES│             │NO      │
                                   ▼             ▼        ▼
                              [FILL AT OPEN] [FILL AT STOP]
```

1. **Gap-Through-Stop:** If a stock opens below the stop price ($P_{\text{open}} \le P_{\text{stop}}$), the trade exits at $P_{\text{open}} \times (1 - \text{slippage})$, never at the stop loss price.
2. **Same-Bar Ambiguity:** If a single daily bar touches both stop loss and target 1 ($P_{\text{low}} \le P_{\text{stop}} \text{ and } P_{\text{high}} \ge P_{\text{t1}}$), the model strictly assumes the stop hit first.
3. **Upper Circuit Veto:** Orders attempting to buy a stock opening at upper circuit ($+4.9\%$ with zero volume range) are rejected as unfillable.
4. **Lower Circuit Delay:** Stocks locked at lower circuit cannot execute sell orders; the exit is deferred to subsequent sessions.
5. **Liquidity Filter:** Minimum average 20-day turnover of $₹5\text{ Crore}$. Position size capped at $\le 1\%$ of 20-day median turnover.

---

## 5. Anti-Repaint Multi-Timeframe (MTF) Weekly Confluence

In swing trading, multi-timeframe analysis is prone to repainting when the current in-progress weekly candle is used to calculate weekly moving averages:

```
Monday Close (Day 1)  ──>  Tuesday Close (Day 2)  ──>  Friday Close (Day 5)
   [Week Incomplete]          [Week Incomplete]           [Week COMPLETED]
```

### Zero-Repaint Solution:
* **Strict Weekly Separation:** Daily bars are aggregated into ISO Monday–Friday weekly candles.
* **Completed Bars Only:** Weekly indicators (**Weekly EMA 10**, **Weekly EMA 30**, **Weekly RSI 14**) are computed exclusively on **completed** prior weekly candles.
* **In-Progress Evaluation:** The current daily close ($P_{\text{today}}$) is evaluated against the completed weekly EMA levels ($P_{\text{today}} > \text{WeeklyEMA}_{10}$).
* **Invariance Guarantee:** Signals generated on Tuesday mid-week evaluate the identical weekly baseline as signals generated on Friday, eliminating mid-week signal repainting.

---

## 6. Systematic Position Sizing & Hard Portfolio Risk Caps

### A. Dynamic Half-Kelly Formula
$$\text{Kelly Fraction } f^* = \frac{b \cdot p - (1 - p)}{b}$$
Where $b = 2.2$ and $p = 0.52$ are **assumptions, not measurements**. Until the forward log has 100+ closed signals, treat sizing as fixed 1% risk; Kelly is capped by that anyway.
$$\text{Base Risk \%} = \min\left(\frac{f^*}{2}, 1.0\%\right)$$

### B. Hard Portfolio Risk Caps
1. **1.0% Maximum Risk Per Trade:** Half-Kelly is strictly capped at $1.0\%$ of total equity. Regardless of score, no single trade risks more than $1.0\%$.
2. **6.0% Portfolio Heat Ceiling:** The sum of open trade risk across all positions cannot exceed $6.0\%$ of equity:
   $$\sum_{i=1}^{N} \text{Risk}_{\text{Position } i} \le 6.0\% \times \text{Equity}$$
3. **Capacity Constraints:** Maximum 8 concurrent swing positions; maximum 2 positions per sector.
4. **Drawdown Circuit Breaker:**
   * **Level 1 (Portfolio Drawdown $\ge 5.0\%$):** Position sizes cut by $50\%$ ($\text{Multiplier} = 0.5$).
   * **Level 2 (Portfolio Drawdown $\ge 10.0\%$):** New entry orders frozen ($\text{Multiplier} = 0.0$) until portfolio equity recovers above the $5\%$ drawdown threshold.

---

## 7. Volatility-Scaled Targets & Trailing Stops

Rather than arbitrary flat targets (e.g., $+10\%$), targets are dynamically scaled to the stock's Average True Range (ATR) and market structure:

| Setup Type | Target 1 (T1) | Target 2 (T2) | Initial Stop Loss |
| :--- | :--- | :--- | :--- |
| **High Velocity Breakout** | $\max(\text{Resistance}_1, \text{Entry} + 2.5 \times \text{ATR})$ | $\max(\text{Resistance}_2, \text{Entry} + 4.5 \times \text{ATR})$ | $\text{Entry} - 1.3 \times \text{ATR}$ |
| **Standard Breakout** | $\max(\text{Resistance}_1, \text{Entry} + 2.0 \times \text{ATR})$ | $\max(\text{Resistance}_2, \text{Entry} + 3.5 \times \text{ATR})$ | $\text{Entry} - 1.6 \times \text{ATR}$ |
| **Trend Pullback** | $\max(\text{Resistance}_1, \text{Entry} + 2.0 \times \text{ATR})$ | $\max(\text{Resistance}_2, \text{Entry} + 3.5 \times \text{ATR})$ | $\text{Entry} - 1.8 \times \text{ATR}$ |
| **Mean Reversion** | Bollinger Middle Band | Bollinger Upper Band | $\text{Entry} - 1.4 \times \text{ATR}$ |

* **Adaptive Escalator Trailing:** When Target 1 is hit, $50\%$ of the position is sold to lock in profit, and the stop loss for the remainder is moved to **Breakeven**. The runner is trailed using the 20-day EMA or a 10-day time stop.

---

## 8. Automated Lookahead-Invariance Test Protocol

The test suite (`server/backtest/test_lookahead_invariance.cjs`) guarantees zero lookahead bias across the quantitative pipeline:

```
[Date Range: 150 Bars]
Cutoff T = 2026-08-17 (Monday)    ──> Assert Bit-for-Bit match at T+1, T+2, T+5, T+10, T+25
Cutoff T = 2026-08-26 (Wednesday) ──> Assert Bit-for-Bit match at T+1, T+2, T+5, T+10, T+25
Cutoff T = 2026-09-04 (Friday)    ──> Assert Bit-for-Bit match at T+1, T+2, T+5, T+10, T+25
```
* **Tested Elements:** Weekly Trend, Weekly Alignment, Weekly EMA10/30, Weekly RSI, Setup Classification, Quality Score, Entry, Stop Loss, Target 1, Target 2.
* **Audit Result:** passes — but note it runs on a deterministic *generated* series, so it proves the weekly-bar logic doesn't peek ahead, not that the strategy works. `server/tests/pipeline.test.cjs` additionally asserts that the full live signal path and the regime series ignore future bars.

---

## 9. Immutable Live Forward Signal Log

To ensure transparent verification before capital is risked, `npm run eod-scan` (cron it for ~16:35 IST, Mon–Fri) logs every qualifying signal after the close and before the next open. User clicks in the UI no longer log signals (that created selection bias). Each entry is also appended to `data/signals_chain.ndjson` as a hash chain — **commit that file to git after each run**; a SQLite file alone is not tamper-proof.

### SQLite Schema (`signals_immutable_log`):
```sql
CREATE TABLE signals_immutable_log (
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
```

* **Cryptographic State Hash:** Each signal is fingerprinted with `SHA-256(symbol|date|entry|stop|target1|score|regime)`. Any retroactive modification invalidates the hash.
* **Public Verification Endpoint:** `GET /api/analysis/signals-audit` and `GET /api/analysis/verify-signal/:uuid`.

---

## 10. Backtest & Baseline Benchmarking

**There are currently no verified performance numbers for this system.** An earlier version of this section published a results table (net return −3.39%, profit factor 0.77, "+0.34R expectancy"). It could not be reproduced and came from a script that (a) silently fell back to engineered synthetic data when Yahoo Finance was unreachable, (b) ignored the playbook's own stops/targets, (c) counted partial exits as separate trades, (d) charged STT on sells only, and (e) never triggered its upper-circuit veto. All five are fixed (see `README_BACKTEST.md`).

Run it yourself: `npm run backtest -- --years 5 --baseline-runs 100`. It uses real data only (hard error otherwise), the same signal code as the live scanner, shared execution rules, a 100-run random-entry baseline distribution, a Nifty buy-and-hold benchmark, an in-sample/out-of-sample split, and prints an explicit pass/fail checklist. The universe is today's liquid leaders, so survivorship bias makes every result an optimistic upper bound.

## 11. Beginner Protection & SEBI Compliance Guardrails

1. **Score framing:** A score is a ranking, not a probability. No hit-rate calibration has been performed yet; any stop-out/target odds must come from the forward log (`/api/analysis/signals-audit`) once it has a meaningful sample.
2. **Prominent Veto Reasons:** Every stock display highlights "Reasons NOT to Trade" (e.g., market regime RISK_OFF, high volatility ATR > 4%, sector concentration full, lower circuit risk) alongside buy signals.
3. **Mandatory Paper-Trading Phase:** The system enforces paper trading with realistic transaction friction and DP fees before live execution is unlocked.
4. **Regulatory Boundary:** StockSage is an algorithmic research and educational decision-support terminal. It does not provide SEBI-registered individualized investment advice or portfolio management services.

---

*StockSage India — Version 3.1.0 Systematic Architecture & Execution Realism Specification.*
