"""Replay, idempotency, fail-closed, and CLI integration tests for nightly/weekly jobs (§6.9)."""

from __future__ import annotations

import shutil
from datetime import date
from pathlib import Path

import pytest

from stocksage.cli import main as cli_main
from stocksage.config import load_config
from stocksage.data import DuckDBLake, SQLiteLedgerStore
from stocksage.jobs import build_weekly_summary, replay_nightly_sessions, run_nightly_for_date
from stocksage.research import generate_synthetic_market, run_backtest
from stocksage.research.backtest import _rebalance_dates

REPO_ROOT = Path(__file__).resolve().parents[2]


def _setup_workspace_copy(tmp_path: Path):
    shutil.copytree(REPO_ROOT / "config", tmp_path / "config")
    (tmp_path / "research").mkdir()
    shutil.copy2(REPO_ROOT / "research" / "registry.yaml", tmp_path / "research" / "registry.yaml")
    cfg = load_config(tmp_path)
    mom = cfg.strategy.strategy_momentum
    return cfg.model_copy(
        update={
            "strategy": cfg.strategy.model_copy(
                update={
                    "strategy_momentum": mom.model_copy(
                        update={
                            "universe": mom.universe.model_copy(update={"pool_size": 25}),
                            "selection": mom.selection.model_copy(update={"n": 5, "buffer_multiple": 2.0}),
                            "weights": mom.weights.model_copy(update={"max_weight": 0.20, "trim_above": 0.30}),
                        }
                    )
                }
            )
        }
    )


def test_nightly_30_session_replay_matches_backtest_positions_and_nav(tmp_path: Path) -> None:
    """§6.9 Replay test: running nightly across 30 sessions matches run_backtest positions & NAV."""
    cfg = _setup_workspace_copy(tmp_path)
    bars, ca, idx = generate_synthetic_market(mode="planted_momentum", n_symbols=20, n_sessions=295, seed=33)
    all_dates = sorted(bars["date"].unique().tolist())
    eval_dates = all_dates[260:290]  # 30 evaluation sessions (includes a month-end rebalance)
    rebal_set = _rebalance_dates(eval_dates, cfg.strategy.strategy_momentum.rebalance.frequency)

    lake = DuckDBLake(tmp_path / cfg.base.paths.lake_dir)
    lake.upsert("bars_raw", bars)
    lake.upsert("corp_actions", ca)
    lake.upsert("index_levels", idx)

    bt = run_backtest(
        bars_raw=bars,
        corp_actions=ca,
        index_levels=idx,
        cfg=cfg,
        initial_capital=1_000_000.0,
        start_date=eval_dates[0],
        end_date=eval_dates[-1],
        run_quality_checks=False,
    )
    replay_pos, replay_nav = replay_nightly_sessions(
        tmp_path,
        session_dates=eval_dates,
        rebalance_dates=rebal_set,
        cfg=cfg,
        initial_capital=1_000_000.0,
    )

    assert replay_pos == bt.tax_ledger.open_positions()
    assert len(replay_nav) == len(bt.nav_daily) == 30
    assert replay_nav[-1]["nav"] == pytest.approx(float(bt.nav_daily["nav"].iloc[-1]), abs=1e-2)

    # Chain integrity, weekly summary, and CLI verify-chain should all pass cleanly
    assert cli_main(["--root", str(tmp_path), "verify-chain"]) == 0
    weekly = build_weekly_summary(tmp_path, eval_dates[-1])
    assert weekly["chain_valid"] is True
    assert weekly["chain_length"] == 30


def test_nightly_idempotent_and_fail_closed_on_injected_jump(tmp_path: Path) -> None:
    cfg = _setup_workspace_copy(tmp_path)
    bars, ca, idx = generate_synthetic_market(mode="planted_momentum", n_symbols=12, n_sessions=270, seed=19)
    all_dates = sorted(bars["date"].unique().tolist())
    t_prev: date = all_dates[-2]
    t_bad: date = all_dates[-1]

    lake = DuckDBLake(tmp_path / cfg.base.paths.lake_dir)
    lake.upsert("bars_raw", bars)
    lake.upsert("corp_actions", ca)
    lake.upsert("index_levels", idx)

    # Run clean day twice -> idempotent order_sheet & nav_daily
    res_a = run_nightly_for_date(tmp_path, t_prev, cfg=cfg, is_rebalance_override=True)
    res_b = run_nightly_for_date(tmp_path, t_prev, cfg=cfg, is_rebalance_override=True)
    assert res_a.quality.passed and res_a.orders == res_b.orders
    assert (tmp_path / cfg.base.paths.reports_dir / "latest.html").exists()

    # Inject unadjusted 10x price jump on t_bad -> nightly must fail closed (exits_only, zero BUY orders)
    bad_bars = bars.copy()
    mask = (bad_bars["date"] == t_bad) & (bad_bars["symbol"] == "SYM000")
    bad_bars.loc[mask, "close"] *= 10.0
    bad_bars.loc[mask, "high"] = bad_bars.loc[mask, "close"] * 1.01
    lake.replace("bars_raw", bad_bars)

    res_bad = run_nightly_for_date(tmp_path, t_bad, cfg=cfg, is_rebalance_override=True)
    assert not res_bad.quality.passed
    assert res_bad.quality.exits_only
    assert all(o.side == "SELL" for o in res_bad.orders)
    assert "NO TRADE" in res_bad.telegram_text
    store = SQLiteLedgerStore(tmp_path / cfg.base.paths.sqlite_path)
    with store.connect() as con:
        status = con.execute("SELECT status FROM runs WHERE run_id = ?", (res_bad.run_id,)).fetchone()["status"]
        assert status == "EXITS_ONLY"
