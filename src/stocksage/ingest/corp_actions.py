"""Corporate action normalization, backward price adjustment, and jump reconciliation."""

from __future__ import annotations

import json
import math
import re
from datetime import date

import httpx
import numpy as np
import pandas as pd

from stocksage.ingest.raw_store import DEFAULT_NSE_HEADERS

SPLIT_PAT = re.compile(r"from\s+(?:rs|re)\.?\s*([0-9.]+).*?to\s+(?:rs|re)\.?\s*([0-9.]+)", re.IGNORECASE)
RATIO_PAT = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*:\s*([0-9]+(?:\.[0-9]+)?)")
DIV_PAT = re.compile(r"(?:rs|re)\.?\s*([0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)


def parse_nse_corp_action_subject(subject: str) -> tuple[str, float, float]:
    """Infer ``(action_type, ratio, cash_amount)`` from NSE corporate-action text."""
    text = subject.strip()
    lower = text.lower()

    if "split" in lower or "sub-division" in lower or "subdivision" in lower:
        match = SPLIT_PAT.search(text)
        if match:
            old_fv = float(match.group(1))
            new_fv = float(match.group(2))
            if new_fv > 0:
                return ("SPLIT", old_fv / new_fv, 0.0)
        ratio_match = RATIO_PAT.search(text)
        if ratio_match:
            new_n, old_n = float(ratio_match.group(1)), float(ratio_match.group(2))
            if old_n > 0:
                return ("SPLIT", new_n / old_n, 0.0)
        return ("SPLIT", 1.0, 0.0)

    if "bonus" in lower:
        ratio_match = RATIO_PAT.search(text)
        if ratio_match:
            bonus_n, held_n = float(ratio_match.group(1)), float(ratio_match.group(2))
            if held_n > 0:
                return ("BONUS", bonus_n / held_n, 0.0)
        return ("BONUS", 0.0, 0.0)

    if "dividend" in lower:
        amt = 0.0
        for m in DIV_PAT.finditer(text):
            amt += float(m.group(1))
        return ("DIVIDEND", 1.0, amt)

    if "demerger" in lower or "arrangement" in lower or "spin" in lower:
        return ("DEMERGER", 1.0, 0.0)

    if "rights" in lower:
        return ("RIGHTS", 1.0, 0.0)

    return ("OTHER", 1.0, 0.0)


def expected_ex_date_price_factor(
    action_type: str,
    ratio: float,
    amount: float,
    prev_close: float | None,
) -> float:
    """Return multiplier applied to historical closes BEFORE ``ex_date``."""
    kind = action_type.upper()
    if kind == "SPLIT":
        if ratio <= 0:
            raise ValueError(f"SPLIT ratio must be > 0, got {ratio}")
        return 1.0 / ratio
    if kind == "BONUS":
        if ratio < 0:
            raise ValueError(f"BONUS ratio must be >= 0, got {ratio}")
        return 1.0 / (1.0 + ratio)
    if kind == "DIVIDEND":
        if prev_close is None or prev_close <= 0 or amount <= 0 or amount >= prev_close:
            return 1.0
        return (prev_close - amount) / prev_close
    if kind in ("DEMERGER", "RIGHTS"):
        return ratio if ratio > 0 else 1.0
    return 1.0


def compute_adj_series(bars_raw: pd.DataFrame, corp_actions: pd.DataFrame) -> pd.DataFrame:
    """Rebuild ``bars_adj`` (`symbol, date, adj_close, adj_factor`) from raw bars and actions.

    Only actions strictly up to the latest bar date are applied; cumulative factors anchor
    the latest trading date at `adj_factor = 1.0` and scale prior sessions backwards.
    """
    if bars_raw.empty:
        return pd.DataFrame(columns=["symbol", "date", "adj_close", "adj_factor"])

    bars = bars_raw[["symbol", "date", "close"]].copy()
    bars["date"] = pd.to_datetime(bars["date"]).dt.date
    bars = bars.sort_values(["symbol", "date"]).reset_index(drop=True)

    if corp_actions.empty:
        bars["adj_factor"] = 1.0
        bars["adj_close"] = bars["close"].astype("float64")
        return bars[["symbol", "date", "adj_close", "adj_factor"]]

    actions = corp_actions.copy()
    actions["ex_date"] = pd.to_datetime(actions["ex_date"]).dt.date
    actions_by_sym = {sym: grp for sym, grp in actions.groupby("symbol")}

    adj_factors = np.ones(len(bars), dtype=np.float64)
    for sym, grp in bars.groupby("symbol", sort=False):
        sym_actions = actions_by_sym.get(sym)
        if sym_actions is None or sym_actions.empty:
            continue

        dates = grp["date"].to_numpy()
        closes = grp["close"].to_numpy(dtype=np.float64)
        idx = grp.index.to_numpy()

        factors = np.ones(len(grp), dtype=np.float64)
        for _, act in sym_actions.iterrows():
            ex_d: date = act["ex_date"]
            pos = int(np.searchsorted(dates, ex_d, side="left"))
            if pos == 0 or pos >= len(dates):
                # Either predates all bars (nothing earlier to adjust) or post-dates latest bar.
                continue
            prev_close = float(closes[pos - 1])
            step_factor = expected_ex_date_price_factor(
                str(act["type"]),
                float(act["ratio"]),
                float(act["amount"]),
                prev_close,
            )
            factors[:pos] *= step_factor
        adj_factors[idx] = factors

    bars["adj_factor"] = adj_factors
    bars["adj_close"] = bars["close"].astype("float64") * bars["adj_factor"]
    return bars[["symbol", "date", "adj_close", "adj_factor"]]


def jump_reconciled_by_action(
    prev_close: float,
    close: float,
    actions_on_date: pd.DataFrame,
    jump_guard_pct: float = 40.0,
) -> bool:
    """Return True if corporate actions on ``ex_date`` explain an apparent overnight jump."""
    if prev_close <= 0 or close <= 0 or actions_on_date.empty:
        return False

    combined_factor = 1.0
    has_structural_action = False
    for _, act in actions_on_date.iterrows():
        kind = str(act["type"]).upper()
        if kind in ("SPLIT", "BONUS", "DEMERGER", "RIGHTS"):
            has_structural_action = True
        combined_factor *= expected_ex_date_price_factor(
            kind,
            float(act["ratio"]),
            float(act["amount"]),
            prev_close,
        )

    if not has_structural_action or combined_factor <= 0 or not math.isfinite(combined_factor):
        return False

    adjusted_prev = prev_close * combined_factor
    adjusted_move_pct = abs(close / adjusted_prev - 1.0) * 100.0
    return adjusted_move_pct <= jump_guard_pct


def parse_nse_corp_actions_json(payload: bytes | str) -> pd.DataFrame:
    """Normalize NSE ``corporates-corporateActions`` JSON payload into ``corp_actions`` schema."""
    text = payload.decode("utf-8") if isinstance(payload, bytes) else payload
    records = json.loads(text)
    if not isinstance(records, list) or not records:
        return pd.DataFrame(columns=["symbol", "ex_date", "type", "ratio", "amount", "source"])

    rows: list[dict[str, object]] = []
    for item in records:
        if not isinstance(item, dict):
            continue
        series = str(item.get("series", "EQ")).strip()
        if series and series != "EQ":
            continue
        ex_raw = item.get("exDate") or item.get("ex_date")
        sym = str(item.get("symbol", "")).strip()
        if not sym or not ex_raw or str(ex_raw).strip() in ("-", ""):
            continue
        parsed_date = pd.to_datetime(str(ex_raw), format="mixed", errors="coerce")
        if pd.isna(parsed_date):
            continue
        kind, ratio, amount = parse_nse_corp_action_subject(str(item.get("subject", "")))
        rows.append(
            {
                "symbol": sym,
                "ex_date": parsed_date.date(),
                "type": kind,
                "ratio": ratio,
                "amount": amount,
                "source": "nse_api",
            }
        )

    if not rows:
        return pd.DataFrame(columns=["symbol", "ex_date", "type", "ratio", "amount", "source"])
    return pd.DataFrame(rows)


def fetch_nse_corp_actions(
    from_date: date,
    to_date: date,
    *,
    timeout_seconds: float = 15.0,
) -> tuple[bytes, pd.DataFrame]:
    """Fetch raw JSON and parsed corporate actions from NSE India."""
    headers = {
        **DEFAULT_NSE_HEADERS,
        "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-actions",
    }
    params = {
        "index": "equities",
        "from_date": from_date.strftime("%d-%m-%Y"),
        "to_date": to_date.strftime("%d-%m-%Y"),
    }
    with httpx.Client(headers=headers, timeout=timeout_seconds, follow_redirects=True) as client:
        client.get("https://www.nseindia.com")
        resp = client.get("https://www.nseindia.com/api/corporates-corporateActions", params=params)
        resp.raise_for_status()
        raw = resp.content
    return raw, parse_nse_corp_actions_json(raw)
