"""Canonical §17.3 Python backend service powering all /api/v3/* endpoints from authoritative StockSage data."""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from stocksage.config import ResolvedAppConfig, load_config
from stocksage.data.lake import DuckDBLake
from stocksage.data.sqlite_store import SQLiteLedgerStore
from stocksage.ingest.corp_actions import compute_adj_series
from stocksage.ledger.chain import verify_ledger_chain
from stocksage.ledger.reconcile import (
    import_fills_csv,
    positions_from_fills,
    reconcile_sheet_vs_fills,
)
from stocksage.quality.checks import run_quality_gate
from stocksage.research.backtest import run_backtest
from stocksage.research.gates import evaluate_kill_switches
from stocksage.research.registry import append_trial, load_registry
from stocksage.research.walkforward import DEFAULT_BASE_VARIANT, apply_variant, build_parameter_grid
from stocksage.signals.momentum import compute_momentum_signals
from stocksage.signals.regime import compute_regime
from stocksage.universe.point_in_time import build_universe_pit


def _json_default(obj: Any) -> Any:
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    if isinstance(obj, Path):
        return obj.as_posix()
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        val = float(obj)
        return None if not math.isfinite(val) else val
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    return str(obj)


def _git_commit_short(repo_root: Path) -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repo_root,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return out or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


class StockSageV3Provider:
    """Authoritative analytical and ledger data facade following the Section 17.3 response contract."""

    def __init__(self, repo_root: str | Path) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.cfg: ResolvedAppConfig = load_config(self.repo_root)
        self.lake = DuckDBLake(self.repo_root / self.cfg.base.paths.lake_dir)
        self.store = SQLiteLedgerStore(self.repo_root / self.cfg.base.paths.sqlite_path)
        self.jsonl_path = self.repo_root / self.cfg.base.paths.sqlite_path.parent / "ledger_chain.jsonl"

    def _latest_session_and_quality(self) -> tuple[date | None, str, dict[str, Any], pd.DataFrame, pd.DataFrame, pd.DataFrame]:
        bars = self.lake.read_df("bars_raw")
        ca = self.lake.read_df("corp_actions")
        idx = self.lake.read_df("index_levels")

        if bars.empty:
            return (
                None,
                "UNAVAILABLE",
                {
                    "state": "NO_TRADE",
                    "checks": [
                        {
                            "name": "freshness_bars",
                            "passed": False,
                            "message": "No EOD bars in Parquet lake yet — run `uv run stocksage backfill` locally.",
                        }
                    ],
                },
                bars,
                ca,
                idx,
            )

        bars["date"] = pd.to_datetime(bars["date"]).dt.date
        if not ca.empty:
            ca["ex_date"] = pd.to_datetime(ca["ex_date"]).dt.date
        if not idx.empty:
            idx["date"] = pd.to_datetime(idx["date"]).dt.date

        latest_date: date = max(bars["date"])
        univ_df = self.lake.read_df("universe_pit")
        prior_syms: set[str] = set()
        if not univ_df.empty:
            univ_df["date"] = pd.to_datetime(univ_df["date"]).dt.date
            earlier = univ_df.loc[univ_df["date"] < latest_date]
            if not earlier.empty:
                prev_d = earlier["date"].max()
                prior_syms = set(earlier.loc[(earlier["date"] == prev_d) & (earlier["eligible"] == True), "symbol"].astype(str))

        qrep = run_quality_gate(
            trade_date=latest_date,
            bars_raw=bars,
            corp_actions=ca,
            index_levels=idx,
            prior_universe_symbols=prior_syms,
            cfg=self.cfg.base.quality,
        )
        age_days = (date.today() - latest_date).days
        status = "STALE" if age_days > self.cfg.base.quality.max_staleness_days else "EOD"
        q_state = "PASS" if qrep.passed else "EXITS_ONLY"
        q_dict = {
            "state": q_state,
            "checks": [
                {
                    "name": c.name,
                    "passed": c.passed,
                    "message": c.message,
                    "flagged_symbols": list(c.flagged_symbols),
                }
                for c in qrep.checks
            ],
        }
        return latest_date, status, q_dict, bars, ca, idx

    def _provenance(self, run_id: str | None = None) -> dict[str, Any]:
        latest_run = None
        with self.store.connect() as con:
            row = con.execute("SELECT run_id, git_commit, config_hash, data_hash FROM runs ORDER BY rowid DESC LIMIT 1").fetchone()
            if row:
                latest_run = dict(row)
        return {
            "run_id": run_id or (latest_run["run_id"] if latest_run else "live-inspect"),
            "code_commit": latest_run["git_commit"] if latest_run else _git_commit_short(self.repo_root),
            "config_hash": self.cfg.canonical_hash(),
            "data_hash": self.lake.snapshot_hash(),
        }

    def _envelope(
        self,
        *,
        as_of: date | None,
        status: str,
        data_quality: dict[str, Any],
        payload: dict[str, Any],
        run_id: str | None = None,
    ) -> dict[str, Any]:
        return {
            "as_of": f"{as_of.isoformat()}T15:30:00+05:30" if as_of else None,
            "status": status,
            "data_quality": data_quality,
            "payload": payload,
            "provenance": self._provenance(run_id=run_id),
        }

    def _compute_today_snapshot(self, latest_date: date, bars: pd.DataFrame, ca: pd.DataFrame, idx: pd.DataFrame):
        mom_cfg = self.cfg.strategy.strategy_momentum
        univ_df, med_map = build_universe_pit(
            trade_date=latest_date,
            bars_raw=bars,
            cfg=mom_cfg.universe,
            corp_actions=ca,
        )
        held_qty, ledger = positions_from_fills(self.store, as_of_date=latest_date, cg_cfg=self.cfg.tax.capital_gains)
        bars_adj = compute_adj_series(bars, ca)
        sig_snap = compute_momentum_signals(
            trade_date=latest_date,
            bars_raw=bars,
            bars_adj=bars_adj,
            universe_pit_today=univ_df,
            score_cfg=mom_cfg.score,
            selection_cfg=mom_cfg.selection,
            extra_symbols=set(held_qty.keys()),
        )

        # Regime (if index missing, degrade honestly without crashing)
        regime_dict: dict[str, Any]
        if not idx.empty and not idx.loc[idx["index"] == mom_cfg.overlay.trend_index].empty:
            reg_snap, _ = compute_regime(
                trade_date=latest_date,
                index_levels=idx,
                above_sma200_count=sig_snap.above_sma200_eligible_count,
                eligible_pool_count=sig_snap.eligible_pool_count,
                cfg=mom_cfg.overlay,
            )
            regime_dict = {
                "trend_state": reg_snap.trend_state,
                "breadth_pct": round(reg_snap.breadth, 2),
                "exposure_E": reg_snap.exposure_E,
                "crash_guard": reg_snap.crash_guard,
                "index_level": reg_snap.index_level,
                "index_sma200": reg_snap.index_sma200,
                "rule_explanation": (
                    f"{mom_cfg.overlay.trend_index} {reg_snap.index_level:,.1f} vs SMA200 {reg_snap.index_sma200:,.1f} "
                    f"(±{mom_cfg.overlay.trend_band_pct:g}% band) | Breadth {reg_snap.breadth:.1f}% vs {mom_cfg.overlay.breadth_min_pct:g}%"
                ),
            }
        else:
            regime_dict = {
                "trend_state": "UNKNOWN",
                "breadth_pct": round(
                    (sig_snap.above_sma200_eligible_count / sig_snap.eligible_pool_count * 100.0)
                    if sig_snap.eligible_pool_count > 0
                    else 0.0,
                    2,
                ),
                "exposure_E": 0.0,
                "crash_guard": False,
                "index_level": None,
                "index_sma200": None,
                "rule_explanation": f"Missing {mom_cfg.overlay.trend_index} benchmark history — fail closed.",
            }
        return univ_df, med_map, held_qty, ledger, sig_snap, regime_dict

    def _portfolio_state_summary(self, latest_date: date | None, bars: pd.DataFrame) -> dict[str, Any]:
        held_qty, ledger = positions_from_fills(self.store, as_of_date=latest_date, cg_cfg=self.cfg.tax.capital_gains)
        close_map: dict[str, float] = {}
        if latest_date is not None and not bars.empty:
            day_df = bars.loc[bars["date"] == latest_date]
            close_map = {str(r.symbol): float(r.close) for r in day_df.itertuples(index=False)}

        with self.store.connect() as con:
            nav_rows = con.execute("SELECT date, nav, cash, exposure, drawdown FROM nav_daily ORDER BY date ASC").fetchall()
            fill_rows = con.execute("SELECT side, qty, price, charges FROM fills").fetchall()

        cash = 1_000_000.0
        for r in fill_rows:
            notional = int(r["qty"]) * float(r["price"])
            chg = float(r["charges"])
            cash += (-notional - chg) if str(r["side"]) == "BUY" else (notional - chg)
        if nav_rows:
            cash = float(nav_rows[-1]["cash"])

        lt_days = self.cfg.tax.capital_gains.ltcg_holding_days
        ref_d = latest_date or date.today()
        holdings: list[dict[str, Any]] = []
        eq_val = 0.0
        unrealised_total = 0.0

        for sym, qty in sorted(held_qty.items()):
            if qty <= 0:
                continue
            lots = ledger.open_lots(sym)
            cost_val = sum(lot.remaining * lot.buy_price for lot in lots)
            avg_cost = cost_val / qty if qty > 0 else 0.0
            cur_px = close_map.get(sym)
            mkt_val = (qty * cur_px) if cur_px is not None else cost_val
            eq_val += mkt_val
            unr = (mkt_val - cost_val) if cur_px is not None else 0.0
            unrealised_total += unr
            earliest_buy = min(lot.buy_date for lot in lots) if lots else ref_d
            held_days = (ref_d - earliest_buy).days
            days_to_ltcg = max(0, (lt_days + 1) - held_days)
            holdings.append(
                {
                    "symbol": sym,
                    "qty": qty,
                    "avg_cost": round(avg_cost, 2),
                    "last_close": round(cur_px, 2) if cur_px is not None else None,
                    "market_value": round(mkt_val, 2),
                    "unrealised_pnl": round(unr, 2),
                    "unrealised_pct": round((cur_px / avg_cost - 1.0) * 100.0, 2) if cur_px and avg_cost > 0 else 0.0,
                    "holding_days": held_days,
                    "tax_bucket": "LTCG" if held_days > lt_days else "STCG",
                    "days_to_ltcg": days_to_ltcg,
                }
            )

        nav = (cash + eq_val) if (held_qty or fill_rows or nav_rows) else 0.0
        for h in holdings:
            h["weight_pct"] = round((h["market_value"] / nav * 100.0), 2) if nav > 0 else 0.0

        realised_total = sum(s.realized_gain for s in ledger.realized_sales)
        peak_nav = max([float(r["nav"]) for r in nav_rows] + ([nav] if nav > 0 else [0.0]))
        dd_pct = ((peak_nav - nav) / peak_nav * 100.0) if peak_nav > 0 else 0.0
        if nav_rows:
            dd_pct = max(dd_pct, float(nav_rows[-1]["drawdown"]))

        return {
            "nav": round(nav, 2),
            "cash": round(cash, 2),
            "equity_value": round(eq_val, 2),
            "invested_pct": round((eq_val / nav * 100.0), 2) if nav > 0 else 0.0,
            "drawdown_pct": round(dd_pct, 2),
            "unrealised_pnl": round(unrealised_total, 2),
            "realised_pnl": round(realised_total, 2),
            "positions_count": len(holdings),
            "holdings": sorted(holdings, key=lambda x: -x["market_value"]),
            "nav_history": [dict(r) for r in nav_rows[-180:]],
        }

    def overview(self) -> dict[str, Any]:
        latest_d, status, q_dict, bars, ca, idx = self._latest_session_and_quality()
        portfolio = self._portfolio_state_summary(latest_d, bars)
        alerts = self._list_alerts_rows()
        chain = verify_ledger_chain(self.store, jsonl_backup_path=self.jsonl_path)

        if latest_d is None:
            return self._envelope(
                as_of=None,
                status="UNAVAILABLE",
                data_quality=q_dict,
                payload={
                    "market_pulse": {
                        "nifty50": None,
                        "nifty500": None,
                        "india_vix": None,
                        "india_vix_status": "UNAVAILABLE",
                        "breadth_pct": None,
                        "regime": {"trend_state": "UNKNOWN", "exposure_E": 0.0, "rule_explanation": "No EOD bars ingested."},
                    },
                    "what_changed": [],
                    "shortlist": [],
                    "excluded_summary": {"total": 0, "eligible": 0},
                    "portfolio_watch": portfolio,
                    "action_centre": [],
                    "operations": {"chain_valid": chain.valid, "chain_length": chain.length, "unread_alerts": sum(1 for a in alerts if a["state"] == "UNREAD")},
                },
            )

        univ_df, med_map, held_qty, _, sig_snap, regime_dict = self._compute_today_snapshot(latest_d, bars, ca, idx)
        # Market pulse from real index_levels (no fake 2.13x/3.28x multipliers or 14.5 VIX!)
        idx_today = idx.loc[idx["date"] == latest_d] if not idx.empty else idx
        idx_map = {str(r.index): float(r.level) for r in idx_today.itertuples(index=False)} if not idx_today.empty else {}

        # Shortlist: top 15 ranked candidates
        sig_df = sig_snap.signals
        day_bars = {str(r.symbol): float(r.close) for r in bars.loc[bars["date"] == latest_d].itertuples(index=False)}
        shortlist: list[dict[str, Any]] = []
        for row in sig_df.dropna(subset=["rank"]).sort_values("rank").head(15).itertuples(index=False):
            sym = str(row.symbol)
            shortlist.append(
                {
                    "rank": int(row.rank),
                    "symbol": sym,
                    "close": day_bars.get(sym),
                    "r6_pct": round(float(row.r6) * 100.0, 2) if pd.notna(row.r6) else None,
                    "r12_pct": round(float(row.r12) * 100.0, 2) if pd.notna(row.r12) else None,
                    "vol_pct": round(float(row.vol) * 100.0, 2) if pd.notna(row.vol) else None,
                    "score": round(float(row.score), 3) if pd.notna(row.score) else None,
                    "flags": str(row.flags),
                    "median_val_cr": round(med_map.get(sym, 0.0) / 1e7, 2),
                    "held_qty": held_qty.get(sym, 0),
                }
            )

        # What changed: latest corporate actions + ledger orders on latest_d
        what_changed: list[dict[str, Any]] = []
        if not ca.empty:
            recent_ca = ca.sort_values("ex_date", ascending=False).head(8)
            for row in recent_ca.itertuples(index=False):
                sym = str(row.symbol)
                what_changed.append(
                    {
                        "event_id": f"CA-{sym}-{row.ex_date.isoformat()}",
                        "symbol": sym,
                        "date": row.ex_date.isoformat(),
                        "type": str(row.type),
                        "title": f"{sym}: {row.type} (ratio={row.ratio:g}, amt=₹{row.amount:g})",
                        "source": str(row.source),
                        "in_portfolio": sym in held_qty,
                    }
                )

        with self.store.connect() as con:
            sheet_rows = con.execute(
                "SELECT date, symbol, side, qty, order_type, limit_price, reason FROM order_sheet WHERE date = ?",
                (latest_d.isoformat(),),
            ).fetchall()
        action_centre = [dict(r) for r in sheet_rows]
        if q_dict["state"] != "PASS":
            action_centre = [a for a in action_centre if a["side"] == "SELL"]

        elig_count = int((univ_df["eligible"] == True).sum()) if not univ_df.empty else 0
        return self._envelope(
            as_of=latest_d,
            status=status,
            data_quality=q_dict,
            payload={
                "market_pulse": {
                    "nifty50": idx_map.get("NIFTY_50"),
                    "nifty500": idx_map.get("NIFTY_500"),
                    "nifty200_momentum30": idx_map.get("NIFTY200_MOMENTUM_30"),
                    "india_vix": idx_map.get("INDIA_VIX"),
                    "india_vix_status": "EOD" if "INDIA_VIX" in idx_map else "UNAVAILABLE",
                    "breadth_pct": regime_dict["breadth_pct"],
                    "regime": regime_dict,
                },
                "what_changed": what_changed,
                "shortlist": shortlist,
                "excluded_summary": {"total": len(univ_df), "eligible": elig_count},
                "portfolio_watch": portfolio,
                "action_centre": action_centre,
                "operations": {
                    "chain_valid": chain.valid,
                    "chain_length": chain.length,
                    "latest_chain_hash": chain.latest_chain_hash,
                    "unread_alerts": sum(1 for a in alerts if a["state"] == "UNREAD"),
                },
            },
        )

    def regime(self) -> dict[str, Any]:
        latest_d, status, q_dict, bars, ca, idx = self._latest_session_and_quality()
        if latest_d is None:
            return self._envelope(as_of=None, status="UNAVAILABLE", data_quality=q_dict, payload={"current": None, "history": []})

        _, _, _, _, _, current_reg = self._compute_today_snapshot(latest_d, bars, ca, idx)
        reg_df = self.lake.read_df("regime")
        hist = reg_df.sort_values("date").tail(120).to_dict("records") if not reg_df.empty else []
        return self._envelope(as_of=latest_d, status=status, data_quality=q_dict, payload={"current": current_reg, "history": hist})

    def discover(
        self,
        *,
        search: str = "",
        eligible_only: bool = True,
        flag_filter: str = "",
        sort_by: str = "rank",
        sort_dir: str = "asc",
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        latest_d, status, q_dict, bars, ca, idx = self._latest_session_and_quality()
        if latest_d is None:
            return self._envelope(
                as_of=None,
                status="UNAVAILABLE",
                data_quality=q_dict,
                payload={"items": [], "total": 0, "page": page, "page_size": page_size},
            )

        univ_df, med_map, held_qty, _, sig_snap, _ = self._compute_today_snapshot(latest_d, bars, ca, idx)
        sig_map = {str(r.symbol): r for r in sig_snap.signals.itertuples(index=False)}
        day_close = {str(r.symbol): float(r.close) for r in bars.loc[bars["date"] == latest_d].itertuples(index=False)}

        rows: list[dict[str, Any]] = []
        q_upper = search.strip().upper()
        for u in univ_df.itertuples(index=False):
            sym = str(u.symbol)
            if q_upper and q_upper not in sym:
                continue
            elig = bool(u.eligible)
            if eligible_only and not elig:
                continue
            s = sig_map.get(sym)
            flags = str(s.flags) if s else "NONE"
            if flag_filter and flag_filter not in flags:
                continue
            rows.append(
                {
                    "symbol": sym,
                    "eligible": elig,
                    "reasons": str(u.reasons),
                    "traded_value_rank": int(u.traded_value_rank) if pd.notna(u.traded_value_rank) else None,
                    "median_val_cr": round(med_map.get(sym, 0.0) / 1e7, 2),
                    "close": day_close.get(sym),
                    "r6_pct": round(float(s.r6) * 100.0, 2) if s and pd.notna(s.r6) else None,
                    "r12_pct": round(float(s.r12) * 100.0, 2) if s and pd.notna(s.r12) else None,
                    "vol_pct": round(float(s.vol) * 100.0, 2) if s and pd.notna(s.vol) else None,
                    "score": round(float(s.score), 3) if s and pd.notna(s.score) else None,
                    "rank": int(s.rank) if s and pd.notna(s.rank) else None,
                    "flags": flags,
                    "held_qty": held_qty.get(sym, 0),
                    "as_of": latest_d.isoformat(),
                }
            )

        allowed_sorts = {"rank", "score", "r6_pct", "r12_pct", "vol_pct", "median_val_cr", "close", "symbol"}
        key_col = sort_by if sort_by in allowed_sorts else "rank"
        reverse = sort_dir.lower() == "desc"
        non_null = [r for r in rows if r[key_col] is not None]
        null_rows = [r for r in rows if r[key_col] is None]
        non_null.sort(key=lambda r: r[key_col], reverse=reverse)
        rows = non_null + null_rows

        total = len(rows)
        start = max(0, (page - 1) * page_size)
        paged = rows[start : start + page_size]
        return self._envelope(
            as_of=latest_d,
            status=status,
            data_quality=q_dict,
            payload={"items": paged, "total": total, "page": page, "page_size": page_size},
        )

    def stock_detail(self, symbol: str) -> dict[str, Any]:
        sym = symbol.strip().upper()
        latest_d, status, q_dict, bars, ca, idx = self._latest_session_and_quality()
        if latest_d is None:
            return self._envelope(as_of=None, status="UNAVAILABLE", data_quality=q_dict, payload={"symbol": sym, "found": False})

        sym_bars = bars.loc[bars["symbol"] == sym].sort_values("date").copy()
        if sym_bars.empty:
            return self._envelope(as_of=latest_d, status=status, data_quality=q_dict, payload={"symbol": sym, "found": False})

        univ_df, med_map, held_qty, ledger, sig_snap, _ = self._compute_today_snapshot(latest_d, bars, ca, idx)
        bars_adj = compute_adj_series(sym_bars, ca)
        sym_adj = sym_bars.merge(bars_adj, on=["symbol", "date"], how="left")

        sig_row = sig_snap.signals.loc[sig_snap.signals["symbol"] == sym]
        u_row = univ_df.loc[univ_df["symbol"] == sym]
        sig_info = sig_row.iloc[0].to_dict() if not sig_row.empty else {}
        u_info = u_row.iloc[0].to_dict() if not u_row.empty else {}

        sym_cas = ca.loc[ca["symbol"] == sym].sort_values("ex_date", ascending=False) if not ca.empty else pd.DataFrame()
        events_list = [
            {
                "event_id": f"CA-{sym}-{r.ex_date.isoformat()}",
                "date": r.ex_date.isoformat(),
                "type": str(r.type),
                "ratio": float(r.ratio),
                "amount": float(r.amount),
                "source": str(r.source),
            }
            for r in sym_cas.itertuples(index=False)
        ]

        candles = [
            {
                "time": r.date.isoformat(),
                "open": float(r.open),
                "high": float(r.high),
                "low": float(r.low),
                "close": float(r.close),
                "adj_close": float(r.adj_close) if pd.notna(r.adj_close) else float(r.close),
                "volume": int(r.volume),
            }
            for r in sym_adj.tail(260).itertuples(index=False)
        ]
        last_close = float(sym_bars["close"].iloc[-1])
        sma200 = sig_snap.sma200_map.get(sym)
        atr14 = sig_snap.atr14_map.get(sym)
        high52 = sig_snap.high_52w_map.get(sym)

        return self._envelope(
            as_of=latest_d,
            status=status,
            data_quality=q_dict,
            payload={
                "found": True,
                "symbol": sym,
                "isin": str(sym_bars["isin"].iloc[-1]),
                "series": str(sym_bars["series"].iloc[-1]),
                "last_close": last_close,
                "sma200": round(sma200, 2) if sma200 else None,
                "atr14": round(atr14, 2) if atr14 else None,
                "high_52w": round(high52, 2) if high52 else None,
                "median_val_cr": round(med_map.get(sym, 0.0) / 1e7, 2),
                "universe": u_info,
                "factors": {
                    "r6": sig_info.get("r6"),
                    "r12": sig_info.get("r12"),
                    "vol": sig_info.get("vol"),
                    "score": sig_info.get("score"),
                    "rank": sig_info.get("rank"),
                    "flags": sig_info.get("flags", "NONE"),
                },
                "fundamentals_status": "UNAVAILABLE (Point-in-time filing adapter not connected yet)",
                "held_qty": held_qty.get(sym, 0),
                "open_lots": [
                    {"lot_id": lot.lot_id, "buy_date": lot.buy_date.isoformat(), "remaining": lot.remaining, "buy_price": lot.buy_price}
                    for lot in ledger.open_lots(sym)
                ],
                "candles": candles,
                "events": events_list,
            },
        )

    def event_study(self, event_id: str) -> dict[str, Any]:
        """Compute empirical abnormal-return event study around a corporate action event (§9.3)."""
        latest_d, status, q_dict, bars, ca, idx = self._latest_session_and_quality()
        parts = event_id.split("-", 2)
        if latest_d is None or len(parts) < 3:
            return self._envelope(as_of=latest_d, status="UNAVAILABLE", data_quality=q_dict, payload={"event_id": event_id, "found": False})

        sym = parts[1].upper()
        try:
            ev_date = date.fromisoformat(parts[2])
        except ValueError:
            return self._envelope(as_of=latest_d, status=status, data_quality=q_dict, payload={"event_id": event_id, "found": False})

        bars_adj = compute_adj_series(bars.loc[bars["symbol"] == sym], ca)
        if bars_adj.empty or len(bars_adj) < 30:
            return self._envelope(
                as_of=latest_d,
                status=status,
                data_quality=q_dict,
                payload={"event_id": event_id, "symbol": sym, "found": True, "sample_sufficient": False, "limitations": "Insufficient price history (<30 sessions)."},
            )

        bars_adj = bars_adj.sort_values("date").reset_index(drop=True)
        dates = bars_adj["date"].tolist()
        closes = bars_adj["adj_close"].to_numpy(dtype=np.float64)
        # First trading date >= ev_date
        pos = next((i for i, d in enumerate(dates) if d >= ev_date), None)
        if pos is None or pos == 0:
            return self._envelope(as_of=latest_d, status=status, data_quality=q_dict, payload={"event_id": event_id, "symbol": sym, "found": True, "sample_sufficient": False})

        idx_bench = idx.loc[idx["index"] == "NIFTY_500"].sort_values("date") if not idx.empty else pd.DataFrame()
        bench_map = {r.date: float(r.level) for r in idx_bench.itertuples(index=False)} if not idx_bench.empty else {}

        windows: dict[str, dict[str, float | None]] = {}
        for label, a, b in (("[-5,-1]", -5, -1), ("[0,+1]", 0, 1), ("[0,+5]", 0, 5), ("[0,+20]", 0, 20)):
            i0 = max(0, pos + a - 1)
            i1 = min(len(closes) - 1, pos + b)
            if pos + a - 1 >= 0 and pos + b < len(closes) and closes[i0] > 0:
                raw_ret = (closes[i1] / closes[i0] - 1.0) * 100.0
                b0 = bench_map.get(dates[i0])
                b1 = bench_map.get(dates[i1])
                bench_ret = ((b1 / b0 - 1.0) * 100.0) if (b0 and b1 and b0 > 0) else None
                windows[label] = {
                    "raw_return_pct": round(raw_ret, 2),
                    "benchmark_return_pct": round(bench_ret, 2) if bench_ret is not None else None,
                    "excess_return_pct": round(raw_ret - bench_ret, 2) if bench_ret is not None else None,
                }
            else:
                windows[label] = {"raw_return_pct": None, "benchmark_return_pct": None, "excess_return_pct": None}

        # Cohort count across same action type in lake
        ev_type = "EVENT"
        cohort_size = 1
        if not ca.empty:
            match_ev = ca.loc[(ca["symbol"] == sym) & (ca["ex_date"] == ev_date)]
            if not match_ev.empty:
                ev_type = str(match_ev["type"].iloc[0])
                cohort_size = int((ca["type"] == ev_type).sum())

        return self._envelope(
            as_of=latest_d,
            status=status,
            data_quality=q_dict,
            payload={
                "event_id": event_id,
                "found": True,
                "symbol": sym,
                "event_type": ev_type,
                "event_date": ev_date.isoformat(),
                "first_tradable_session": dates[pos].isoformat(),
                "cohort_size": cohort_size,
                "sample_sufficient": cohort_size >= 10,
                "windows": windows,
                "limitations": "Single-event return & available cohort only; insufficient history if cohort < 10. Not a causal claim.",
            },
        )

    def intelligence_feed(self) -> dict[str, Any]:
        latest_d, status, q_dict, _bars, ca, _idx = self._latest_session_and_quality()
        held_qty, _ = positions_from_fills(self.store, as_of_date=latest_d, cg_cfg=self.cfg.tax.capital_gains)

        events: list[dict[str, Any]] = []
        if not ca.empty:
            for r in ca.sort_values("ex_date", ascending=False).head(40).itertuples(index=False):
                sym = str(r.symbol)
                events.append(
                    {
                        "event_id": f"CA-{sym}-{r.ex_date.isoformat()}",
                        "symbol": sym,
                        "event_type": str(r.type),
                        "effective_at": r.ex_date.isoformat(),
                        "source": str(r.source),
                        "facts": f"{sym} {r.type}: ratio={r.ratio:g}, cash_amount=₹{r.amount:g}",
                        "in_portfolio": sym in held_qty,
                        "confidence": "HIGH (Exchange Filing)" if "nse" in str(r.source).lower() else "MEDIUM",
                    }
                )

        transmission_cards = [
            {
                "channel": "Macro Rates / RBI & US 10Y",
                "global_event": "US Yield & RBI Policy Stance",
                "exposure_coverage": "UNKNOWN (Revenue/debt geographic mapping pending Phase 4)",
                "affected_sectors": ["IT Services", "Banking & NBFCs", "Capital Goods"],
                "disconfirmation": "Domestic liquidity surplus or hedging offsets FX/rate sensitivity.",
            },
            {
                "channel": "Commodity / Brent Crude",
                "global_event": "Crude Oil Supply & Freight Shifts",
                "exposure_coverage": "UNKNOWN (Supplier/input-cost graph pending Phase 4)",
                "affected_sectors": ["Oil Marketing / Paints / Chemicals", "Aviation / Logistics"],
                "disconfirmation": "Pass-through pricing power or inventory gains buffer margins.",
            },
        ]

        return self._envelope(
            as_of=latest_d,
            status=status,
            data_quality=q_dict,
            payload={"events": events, "global_transmission": transmission_cards},
        )

    def portfolio_summary(self) -> dict[str, Any]:
        latest_d, status, q_dict, bars, _, _ = self._latest_session_and_quality()
        summary = self._portfolio_state_summary(latest_d, bars)
        with self.store.connect() as con:
            sheet_d = con.execute("SELECT MAX(date) AS d FROM order_sheet").fetchone()
            fill_d = con.execute("SELECT MAX(date) AS d FROM fills").fetchone()
        reconcile = None
        if sheet_d and sheet_d["d"] and fill_d and fill_d["d"]:
            rep = reconcile_sheet_vs_fills(
                self.store,
                sheet_date=date.fromisoformat(str(sheet_d["d"])),
                fill_date=date.fromisoformat(str(fill_d["d"])),
            )
            reconcile = {
                "clean": rep.clean,
                "matched_count": rep.matched_count,
                "issues": [{"symbol": i.symbol, "type": i.issue_type, "detail": i.detail} for i in rep.issues],
            }
        return self._envelope(
            as_of=latest_d,
            status=status,
            data_quality=q_dict,
            payload={**summary, "reconciliation": reconcile},
        )

    def portfolio_import_csv(self, csv_text: str) -> dict[str, Any]:
        tmp_csv = self.repo_root / "data" / "_tmp_import_fills.csv"
        tmp_csv.parent.mkdir(parents=True, exist_ok=True)
        try:
            tmp_csv.write_text(csv_text, encoding="utf-8")
            imported = import_fills_csv(self.store, tmp_csv)
        finally:
            tmp_csv.unlink(missing_ok=True)
        return self.portfolio_summary() | {"imported_fill_ids": imported}

    def portfolio_scenario(self, *, market_shock_pct: float = -10.0) -> dict[str, Any]:
        """Deterministic portfolio sensitivity simulation (never modifies holdings)."""
        latest_d, status, q_dict, bars, _, _ = self._latest_session_and_quality()
        summary = self._portfolio_state_summary(latest_d, bars)
        shock = float(market_shock_pct) / 100.0
        shocked_holdings = []
        shocked_eq = 0.0
        for h in summary["holdings"]:
            # Beta=1.0 deterministic baseline sensitivity unless empirical beta window >= 60d exists
            new_val = round(h["market_value"] * (1.0 + shock), 2)
            shocked_eq += new_val
            shocked_holdings.append({**h, "shocked_value": new_val, "impact_inr": round(new_val - h["market_value"], 2)})
        shocked_nav = round(summary["cash"] + shocked_eq, 2)
        return self._envelope(
            as_of=latest_d,
            status=status,
            data_quality=q_dict,
            payload={
                "scenario": f"Deterministic {market_shock_pct:+.1f}% equity shock (unit sensitivity assumption)",
                "current_nav": summary["nav"],
                "shocked_nav": shocked_nav,
                "nav_impact_inr": round(shocked_nav - summary["nav"], 2),
                "nav_impact_pct": round((shocked_nav / summary["nav"] - 1.0) * 100.0, 2) if summary["nav"] > 0 else 0.0,
                "holdings": shocked_holdings,
            },
        )

    def strategies(self) -> dict[str, Any]:
        latest_d, status, q_dict, _bars, _, _ = self._latest_session_and_quality()
        reg_data = load_registry(self.repo_root / "research" / "registry.yaml")
        g_cfg = self.cfg.gates
        return self._envelope(
            as_of=latest_d,
            status=status,
            data_quality=q_dict,
            payload={
                "hypotheses": reg_data.get("pre_registered_hypotheses", []),
                "grid_size": len(build_parameter_grid()),
                "trials": reg_data.get("trials", [])[-25:],
                "total_trials": len(reg_data.get("trials", [])),
                "gates": {
                    "G1": g_cfg.g1_research.model_dump(),
                    "G2": g_cfg.g2_paper.model_dump(),
                    "G3": g_cfg.g3_small_live.model_dump(),
                },
                "sleeves": [
                    {"name": "M — Momentum Core", "status": "CONTROL (Researching G1)", "allocation": "Up to 100% E"},
                    {"name": "C — Liquid Sleeve", "status": "ACTIVE", "allocation": "100% - E"},
                    {"name": "S — Swing Satellite", "status": "PARKED (0%)", "allocation": "0% until G1 + corr < 0.7"},
                ],
            },
        )

    def launch_backtest(self, *, mode: str = "real_or_error", n_top: int = 20) -> dict[str, Any]:
        latest_d, status, q_dict, bars, ca, idx = self._latest_session_and_quality()
        if latest_d is None or len(bars["date"].unique()) < 260:
            return self._envelope(
                as_of=latest_d,
                status="UNAVAILABLE",
                data_quality=q_dict,
                payload={
                    "ran": False,
                    "reason": "Need >= 260 EOD trading sessions in DuckDB lake to run real backtest. Synthetic fixtures are never auto-substituted (Acceptance Q-02).",
                },
            )
        patched = apply_variant(self.cfg, DEFAULT_BASE_VARIANT)
        mom = patched.strategy.strategy_momentum
        patched = patched.model_copy(
            update={"strategy": patched.strategy.model_copy(update={"strategy_momentum": mom.model_copy(update={"selection": mom.selection.model_copy(update={"n": int(n_top)})})})}
        )
        all_dates = sorted(bars["date"].unique().tolist())
        bt = run_backtest(bars_raw=bars, corp_actions=ca, index_levels=idx, cfg=patched, start_date=all_dates[252])
        run_id = f"lab-{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}"
        append_trial(
            self.repo_root / "research" / "registry.yaml",
            run_id=run_id,
            hypothesis_id="H1",
            split="interactive",
            variant_label=f"n={n_top}|6m+12m|monthly",
            config_hash=bt.config_hash,
            data_hash=bt.data_hash or self.lake.snapshot_hash(),
            git_commit=_git_commit_short(self.repo_root),
            metrics={"cagr_pct": bt.metrics.cagr_pct, "max_dd": bt.metrics.max_drawdown_pct, "sharpe": bt.metrics.sharpe},
            gate_passed=False,
            notes="Triggered via Strategy Lab UI",
        )
        return self._envelope(
            as_of=latest_d,
            status=status,
            data_quality=q_dict,
            payload={
                "ran": True,
                "run_id": run_id,
                "metrics": {
                    "cagr_pct": round(bt.metrics.cagr_pct, 2),
                    "max_drawdown_pct": round(bt.metrics.max_drawdown_pct, 2),
                    "sharpe": round(bt.metrics.sharpe, 2),
                    "sortino": round(bt.metrics.sortino, 2),
                    "annual_turnover_pct": round(bt.metrics.annual_turnover_pct, 1),
                    "n_sessions": bt.metrics.n_sessions,
                },
            },
        )

    def system_health(self) -> dict[str, Any]:
        latest_d, status, q_dict, bars, ca, idx = self._latest_session_and_quality()
        chain = verify_ledger_chain(self.store, jsonl_backup_path=self.jsonl_path)
        with self.store.connect() as con:
            runs = [dict(r) for r in con.execute("SELECT run_id, git_commit, config_hash, data_hash, started, finished, status FROM runs ORDER BY rowid DESC LIMIT 15").fetchall()]
            raw_count = int(con.execute("SELECT COUNT(*) AS n FROM raw_files").fetchone()["n"])
        return self._envelope(
            as_of=latest_d,
            status=status,
            data_quality=q_dict,
            payload={
                "lake_counts": {
                    "bars_raw": len(bars),
                    "corp_actions": len(ca),
                    "index_levels": len(idx),
                    "raw_archives": raw_count,
                },
                "chain": {
                    "valid": chain.valid,
                    "length": chain.length,
                    "latest_chain_hash": chain.latest_chain_hash,
                    "error": chain.error,
                },
                "runs": runs,
            },
        )

    def _list_alerts_rows(self) -> list[dict[str, Any]]:
        with self.store.connect() as con:
            rows = con.execute("SELECT * FROM alert_records ORDER BY created_at DESC LIMIT 100").fetchall()
        return [dict(r) for r in rows]

    def alerts_sync_and_list(self) -> dict[str, Any]:
        latest_d, status, q_dict, bars, _, _ = self._latest_session_and_quality()
        portfolio = self._portfolio_state_summary(latest_d, bars)
        kill_msgs = evaluate_kill_switches(
            cfg=self.cfg.gates,
            live_drawdown_pct=portfolio["drawdown_pct"],
            data_integrity_ok=(q_dict["state"] == "PASS"),
            twelve_month_excess_pct=0.0,
        )
        now_iso = datetime.now(UTC).isoformat()
        with self.store.connect() as con:
            for msg in kill_msgs:
                d_key = hashlib.sha256(f"{latest_d}|{msg[:32]}".encode()).hexdigest()[:16]
                exists = con.execute("SELECT alert_id FROM alert_records WHERE dedupe_key = ?", (d_key,)).fetchone()
                if not exists:
                    con.execute(
                        """
                        INSERT INTO alert_records (alert_id, dedupe_key, severity, category, title, why_relevant, affected_symbols, state, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'UNREAD', ?, ?)
                        """,
                        (f"ALT-{d_key}", d_key, "CRITICAL", "GATE_OR_KILL_SWITCH", msg, "Critical system guard triggered.", "", now_iso, now_iso),
                    )
        return self._envelope(as_of=latest_d, status=status, data_quality=q_dict, payload={"alerts": self._list_alerts_rows()})

    def update_alert_state(self, alert_id: str, new_state: str) -> dict[str, Any]:
        if new_state not in ("UNREAD", "ACKNOWLEDGED", "MUTED", "SNOOZED"):
            raise ValueError(f"Unsupported alert state: {new_state}")
        with self.store.connect() as con:
            con.execute(
                "UPDATE alert_records SET state = ?, updated_at = ? WHERE alert_id = ?",
                (new_state, datetime.now(UTC).isoformat(), alert_id),
            )
        return self.alerts_sync_and_list()

    def research_notes_list(self) -> dict[str, Any]:
        latest_d, status, q_dict, _, _, _ = self._latest_session_and_quality()
        with self.store.connect() as con:
            notes = [dict(r) for r in con.execute("SELECT * FROM research_notes ORDER BY updated_at DESC LIMIT 50").fetchall()]
        return self._envelope(as_of=latest_d, status=status, data_quality=q_dict, payload={"notes": notes})

    def research_note_save(self, *, title: str, body: str, symbol: str = "", tags: str = "") -> dict[str, Any]:
        now_iso = datetime.now(UTC).isoformat()
        nid = "NOTE-" + hashlib.sha256(f"{title}|{now_iso}".encode()).hexdigest()[:12]
        with self.store.connect() as con:
            con.execute(
                "INSERT INTO research_notes (note_id, symbol, title, body, tags, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (nid, symbol.strip().upper(), title.strip(), body.strip(), tags.strip(), now_iso, now_iso),
            )
        return self.research_notes_list()


def _cli_main() -> int:
    import sys

    if len(sys.argv) < 2:
        sys.stderr.write("Usage: python -m stocksage.v3 <action> [repo_root]\n")
        return 1
    action = sys.argv[1]
    root = sys.argv[2] if len(sys.argv) > 2 else "."
    raw_in = sys.stdin.read().strip()
    args = json.loads(raw_in) if raw_in else {}
    prov = StockSageV3Provider(root)

    dispatch = {
        "overview": lambda: prov.overview(),
        "regime": lambda: prov.regime(),
        "discover": lambda: prov.discover(**args),
        "stock_detail": lambda: prov.stock_detail(args.get("symbol", "")),
        "event_study": lambda: prov.event_study(args.get("event_id", "")),
        "intelligence": lambda: prov.intelligence_feed(),
        "portfolio_summary": lambda: prov.portfolio_summary(),
        "portfolio_import": lambda: prov.portfolio_import_csv(args.get("csv_text", "")),
        "portfolio_scenario": lambda: prov.portfolio_scenario(market_shock_pct=float(args.get("market_shock_pct", -10.0))),
        "strategies": lambda: prov.strategies(),
        "launch_backtest": lambda: prov.launch_backtest(n_top=int(args.get("n_top", 20))),
        "system_health": lambda: prov.system_health(),
        "alerts": lambda: prov.alerts_sync_and_list(),
        "alert_state": lambda: prov.update_alert_state(args["alert_id"], args["state"]),
        "notes_list": lambda: prov.research_notes_list(),
        "note_save": lambda: prov.research_note_save(
            title=args.get("title", "Untitled"),
            body=args.get("body", ""),
            symbol=args.get("symbol", ""),
            tags=args.get("tags", ""),
        ),
    }
    if action not in dispatch:
        sys.stderr.write(f"Unknown v3 action: {action}\n")
        return 2
    result = dispatch[action]()
    sys.stdout.write(json.dumps(result, default=_json_default))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())
