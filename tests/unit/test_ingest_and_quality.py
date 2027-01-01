"""Unit tests for NSE UDiFF/legacy parsers, corporate action adjustment, and fail-closed quality gate."""

from __future__ import annotations

import io
import zipfile
from datetime import date

import pandas as pd
import pytest

from stocksage.config import QualityConfig
from stocksage.ingest import (
    compute_adj_series,
    parse_index_csv,
    parse_legacy_bhavcopy,
    parse_nse_corp_action_subject,
    parse_nse_corp_actions_json,
    parse_nse_daily_indices_csv,
    parse_udiff_bhavcopy,
)
from stocksage.quality import run_quality_gate


def _make_zip_csv(filename: str, csv_text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(filename, csv_text)
    return buf.getvalue()


def test_udiff_and_legacy_parsers_produce_canonical_schema() -> None:
    udiff_csv = (
        "TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,"
        "OpnPric,HghPric,LwPric,ClsPric,PrvsClsgPric,TtlTradgVol,TtlTrfVal\n"
        "2026-12-30,2026-12-30,CM,NSE,STK,123,INE002A01018,RELIANCE,EQ,1200,1225,1195,1218,1205,1000000,1215000000\n"
        "2026-12-30,2026-12-30,CM,NSE,STK,124,INE000X00001,T2TSTOCK,BE,100,102,99,101,100,5000,505000\n"
    )
    udiff_zip = _make_zip_csv("BhavCopy_NSE_CM_0_0_0_20261230_F_0000.csv", udiff_csv)
    df_u = parse_udiff_bhavcopy(udiff_zip)

    assert len(df_u) == 1
    assert df_u.loc[0, "symbol"] == "RELIANCE"
    assert df_u.loc[0, "date"] == date(2026, 12, 30)
    assert float(df_u.loc[0, "close"]) == 1218.0
    assert df_u.loc[0, "source"] == "nse_udiff"

    legacy_csv = (
        "SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,LAST,PREVCLOSE,TOTTRDQTY,TOTTRDVAL,TIMESTAMP,ISIN\n"
        "RELIANCE,EQ,2400,2450,2390,2436,2435,2410,500000,1215000000,30-JUN-2024,INE002A01018\n"
        "SMALLBE,BE,50,51,49,50,50,50,1000,50000,30-JUN-2024,INE999A01011\n"
    )
    legacy_zip = _make_zip_csv("cm30JUN2024bhav.csv", legacy_csv)
    df_l = parse_legacy_bhavcopy(legacy_zip)

    assert list(df_l.columns) == list(df_u.columns)
    assert len(df_l) == 1
    assert df_l.loc[0, "date"] == date(2024, 6, 30)
    assert df_l.loc[0, "source"] == "nse_legacy"


def test_corp_action_adjustment_handles_split_bonus_and_dividend() -> None:
    assert parse_nse_corp_action_subject("Face Value Split (Sub-Division) - From Rs 10/- To Rs 2/-") == ("SPLIT", 5.0, 0.0)
    assert parse_nse_corp_action_subject("Bonus 1:1") == ("BONUS", 1.0, 0.0)
    assert parse_nse_corp_action_subject("Interim Dividend - Rs 15 Per Share") == ("DIVIDEND", 1.0, 15.0)

    bars = pd.DataFrame(
        [
            {"symbol": "ABC", "date": date(2026, 1, 1), "close": 1000.0},
            {"symbol": "ABC", "date": date(2026, 1, 2), "close": 200.0},  # 1:5 split ex-date
            {"symbol": "ABC", "date": date(2026, 1, 5), "close": 210.0},
        ]
    )
    actions = pd.DataFrame(
        [
            {
                "symbol": "ABC",
                "ex_date": date(2026, 1, 2),
                "type": "SPLIT",
                "ratio": 5.0,
                "amount": 0.0,
                "source": "nse",
            }
        ]
    )
    adj = compute_adj_series(bars, actions)
    assert adj.loc[0, "adj_close"] == pytest.approx(200.0)
    assert adj.loc[1, "adj_close"] == pytest.approx(200.0)
    assert adj.loc[2, "adj_close"] == pytest.approx(210.0)


def test_quality_gate_fails_closed_on_injected_errors_and_passes_split() -> None:
    t1 = date(2026, 12, 29)
    t2 = date(2026, 12, 30)
    bars = pd.DataFrame(
        [
            {
                "symbol": "INFY",
                "date": t1,
                "open": 1000.0,
                "high": 1010.0,
                "low": 990.0,
                "close": 1000.0,
                "prev_close": 995.0,
                "volume": 500_000,
                "value": 5e8,
                "series": "EQ",
                "isin": "INE009A01021",
                "source": "nse_udiff",
                "file_hash": "h1",
            },
            {
                "symbol": "INFY",
                "date": t2,
                "open": 200.0,
                "high": 205.0,
                "low": 198.0,
                "close": 200.0,
                "prev_close": 1000.0,
                "volume": 2_500_000,
                "value": 5e8,
                "series": "EQ",
                "isin": "INE009A01021",
                "source": "nse_udiff",
                "file_hash": "h2",
            },
        ]
    )
    index_csv = b"Date,Total Returns Index\n2026-12-29,30000\n2026-12-30,30150\n"
    indices = parse_index_csv(index_csv, index_name="NIFTY_500", is_total_return=True)
    empty_actions = pd.DataFrame(columns=["symbol", "ex_date", "type", "ratio", "amount", "source"])
    qcfg = QualityConfig()

    # Without corporate action, an -80% overnight drop fails closed (exits_only=True).
    fail_report = run_quality_gate(
        trade_date=t2,
        bars_raw=bars,
        corp_actions=empty_actions,
        index_levels=indices,
        prior_universe_symbols={"INFY"},
        cfg=qcfg,
    )
    assert not fail_report.passed
    assert fail_report.exits_only
    assert fail_report.flagged_by_check["jump_guard"] == ("INFY",)

    # With matching 1:5 split on ex_date, jump is reconciled and gate passes.
    split_actions = pd.DataFrame(
        [
            {
                "symbol": "INFY",
                "ex_date": t2,
                "type": "SPLIT",
                "ratio": 5.0,
                "amount": 0.0,
                "source": "nse",
            }
        ]
    )
    pass_report = run_quality_gate(
        trade_date=t2,
        bars_raw=bars,
        corp_actions=split_actions,
        index_levels=indices,
        prior_universe_symbols={"INFY"},
        cfg=qcfg,
    )
    assert pass_report.passed
    assert not pass_report.exits_only

    # Missing benchmark index on t2 fails closed.
    stale_index = indices.loc[indices["date"] == t1].copy()
    stale_report = run_quality_gate(
        trade_date=t2,
        bars_raw=bars,
        corp_actions=split_actions,
        index_levels=stale_index,
        prior_universe_symbols={"INFY"},
        cfg=qcfg,
    )
    assert not stale_report.passed
    assert stale_report.exits_only


def test_nse_daily_indices_and_corp_actions_json_parsing() -> None:
    ind_csv = (
        b"Index Name,Index Date,Open Index Value,High Index Value,Low Index Value,Closing Index Value,Points Change,Change(%)\n"
        b"Nifty 50,31-12-2026,25113.45,25309.9,25045.1,25309.9,231.25,.92\n"
        b"Nifty 500,31-12-2026,22000.0,22200.0,21900.0,22150.5,150.5,.68\n"
    )
    idx_df = parse_nse_daily_indices_csv(ind_csv)
    assert set(idx_df["index"]) == {"NIFTY_50", "NIFTY_500"}
    assert float(idx_df.loc[idx_df["index"] == "NIFTY_500", "level"].iloc[0]) == pytest.approx(22150.5)

    ca_json = (
        '[{"symbol":"TESTCO","series":"EQ","exDate":"31-Dec-2026","subject":"Interim Dividend - Re 1/- Per Share"},'
        '{"symbol":"IGNOREBE","series":"BE","exDate":"31-Dec-2026","subject":"Dividend - Rs 5"}]'
    )
    ca_df = parse_nse_corp_actions_json(ca_json)
    assert len(ca_df) == 1
    assert ca_df.loc[0, "type"] == "DIVIDEND"
    assert float(ca_df.loc[0, "amount"]) == pytest.approx(1.0)
