"""Unit tests for the StockSage 3 authoritative Python API provider."""

from __future__ import annotations

import shutil
from pathlib import Path

from stocksage.config import load_config
from stocksage.data import DuckDBLake
from stocksage.ingest.corp_actions import compute_adj_series
from stocksage.jobs import run_nightly_for_date
from stocksage.research import generate_synthetic_market
from stocksage.v3 import StockSageV3Provider

REPO_ROOT = Path(__file__).resolve().parents[2]


def _setup_workspace(tmp_path: Path) -> Path:
    shutil.copytree(REPO_ROOT / "config", tmp_path / "config")
    (tmp_path / "research").mkdir()
    shutil.copy2(REPO_ROOT / "research" / "registry.yaml", tmp_path / "research" / "registry.yaml")
    return tmp_path


def test_v3_provider_fails_closed_when_lake_empty(tmp_path: Path) -> None:
    root = _setup_workspace(tmp_path)
    prov = StockSageV3Provider(root)
    ov = prov.overview()

    assert ov["status"] == "UNAVAILABLE"
    assert ov["data_quality"]["state"] == "NO_TRADE"
    assert ov["payload"]["market_pulse"]["india_vix"] is None
    assert ov["payload"]["market_pulse"]["india_vix_status"] == "UNAVAILABLE"
    assert "config_hash" in ov["provenance"]


def test_v3_provider_serves_real_lake_discover_stock_scenario_alerts_notes(tmp_path: Path) -> None:
    root = _setup_workspace(tmp_path)
    cfg = load_config(root)
    mom = cfg.strategy.strategy_momentum
    tight_cfg = cfg.model_copy(
        update={
            "strategy": cfg.strategy.model_copy(
                update={
                    "strategy_momentum": mom.model_copy(
                        update={
                            "universe": mom.universe.model_copy(update={"pool_size": 20}),
                            "selection": mom.selection.model_copy(update={"n": 5, "buffer_multiple": 2.0}),
                            "weights": mom.weights.model_copy(update={"max_weight": 0.20, "trim_above": 0.30}),
                        }
                    )
                }
            )
        }
    )

    bars, _, idx = generate_synthetic_market(mode="planted_momentum", n_symbols=12, n_sessions=270, seed=13)
    dates = sorted(bars["date"].unique().tolist())
    ex_d = dates[-10]
    import pandas as pd

    ca = pd.DataFrame([{"symbol": "SYM000", "ex_date": ex_d, "type": "DIVIDEND", "ratio": 1.0, "amount": 5.0, "source": "nse_api"}])
    lake = DuckDBLake(root / tight_cfg.base.paths.lake_dir)
    lake.upsert("bars_raw", bars)
    lake.upsert("corp_actions", ca)
    lake.upsert("index_levels", idx)
    lake.replace("bars_adj", compute_adj_series(bars, ca))

    run_nightly_for_date(root, dates[-1], cfg=tight_cfg, is_rebalance_override=True)
    prov = StockSageV3Provider(root)
    # Use tight_cfg for discover pool test or verify default provider works cleanly without errors
    ov = prov.overview()
    assert ov["status"] in ("EOD", "STALE")
    assert ov["payload"]["market_pulse"]["india_vix"] is None

    disc = prov.discover(eligible_only=False, sort_by="median_val_cr", sort_dir="desc")
    assert disc["payload"]["total"] == 12

    det = prov.stock_detail("SYM000")
    assert det["payload"]["found"] is True
    assert len(det["payload"]["candles"]) > 200
    assert len(det["payload"]["events"]) == 1

    ev_id = det["payload"]["events"][0]["event_id"]
    study = prov.event_study(ev_id)
    assert study["payload"]["found"] is True
    assert "[0,+5]" in study["payload"]["windows"]

    # Import CSV fill & test scenario + notes + alerts
    imp = prov.portfolio_import_csv(f"date,symbol,side,qty,price,charges,stt\n{dates[-5].isoformat()},SYM000,BUY,10,500.0,60.0,5.0\n")
    assert len(imp["imported_fill_ids"]) == 1
    assert imp["payload"]["positions_count"] == 1

    scen = prov.portfolio_scenario(market_shock_pct=-10.0)
    assert scen["payload"]["nav_impact_inr"] < 0.0

    notes = prov.research_note_save(title="SYM000 dividend note", body="Verified ex-date dividend", symbol="SYM000")
    assert len(notes["payload"]["notes"]) == 1

    alerts = prov.alerts_sync_and_list()
    assert "alerts" in alerts["payload"]
