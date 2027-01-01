"""Typed YAML configuration schemas, loaders, and deterministic config hashing."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    """Base Pydantic model rejecting unknown config keys so typos fail fast."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class PathsConfig(StrictModel):
    raw_dir: Path = Path("data/raw")
    lake_dir: Path = Path("data/lake")
    manual_drop_dir: Path = Path("data/manual_drop")
    sqlite_path: Path = Path("data/ledger.sqlite")
    reports_dir: Path = Path("reports")


class IngestConfig(StrictModel):
    timeout_seconds: float = Field(gt=0, default=15.0)
    max_retries: int = Field(ge=0, default=3)
    retry_backoff_seconds: float = Field(ge=0, default=2.0)
    request_delay_seconds: float = Field(ge=0, default=0.75)
    default_series: list[str] = Field(default_factory=lambda: ["EQ"])


class QualityConfig(StrictModel):
    min_universe_coverage: float = Field(gt=0, le=1.0, default=0.99)
    jump_guard_pct: float = Field(gt=0, default=40.0)
    crosscheck_max_diff_pct: float = Field(gt=0, default=1.0)
    max_staleness_days: int = Field(ge=0, default=3)
    min_positive_volume_share: float = Field(ge=0, le=1.0, default=0.90)
    benchmark_index: str = "NIFTY_500"


class BaseConfig(StrictModel):
    project: str = "stocksage2"
    timezone: str = "Asia/Kolkata"
    paths: PathsConfig = Field(default_factory=PathsConfig)
    ingest: IngestConfig = Field(default_factory=IngestConfig)
    quality: QualityConfig = Field(default_factory=QualityConfig)


class BrokerageConfig(StrictModel):
    pct: float = Field(ge=0, default=0.0)
    flat_per_order: float = Field(ge=0, default=0.0)
    cap_per_order: float | None = Field(default=20.0, ge=0)


class SttConfig(StrictModel):
    buy_pct: float = Field(ge=0, default=0.1)
    sell_pct: float = Field(ge=0, default=0.1)
    round_to_rupee: bool = True


class ExchangeFeeConfig(StrictModel):
    txn_pct: float = Field(ge=0, default=0.00297)


class SebiFeeConfig(StrictModel):
    turnover_per_cr: float = Field(ge=0, default=10.0)


class StampDutyConfig(StrictModel):
    buy_pct: float = Field(ge=0, default=0.015)
    round_to_rupee: bool = True


class GstConfig(StrictModel):
    pct: float = Field(ge=0, default=18.0)


class DpChargeConfig(StrictModel):
    per_sell_scrip_day: float = Field(ge=0, default=15.93)
    includes_gst: bool = True


class ImpactConfig(StrictModel):
    base_bps: float = Field(ge=0, default=10.0)
    coeff_bps: float = Field(ge=0, default=100.0)
    cap_bps: float = Field(gt=0, default=150.0)

    @model_validator(mode="after")
    def _cap_at_least_base(self) -> ImpactConfig:
        if self.cap_bps < self.base_bps:
            raise ValueError("impact.cap_bps must be >= impact.base_bps")
        return self


class CostsConfig(StrictModel):
    effective_from: str
    brokerage: BrokerageConfig = Field(default_factory=BrokerageConfig)
    stt: SttConfig = Field(default_factory=SttConfig)
    exchange: ExchangeFeeConfig = Field(default_factory=ExchangeFeeConfig)
    sebi: SebiFeeConfig = Field(default_factory=SebiFeeConfig)
    stamp_duty: StampDutyConfig = Field(default_factory=StampDutyConfig)
    gst: GstConfig = Field(default_factory=GstConfig)
    dp_charge: DpChargeConfig = Field(default_factory=DpChargeConfig)
    impact: ImpactConfig = Field(default_factory=ImpactConfig)


class CapitalGainsTaxConfig(StrictModel):
    stcg_rate: float = Field(ge=0, le=1.0, default=0.20)
    ltcg_rate: float = Field(ge=0, le=1.0, default=0.125)
    ltcg_annual_exemption_inr: float = Field(ge=0, default=125000.0)
    cess_rate: float = Field(ge=0, le=1.0, default=0.04)
    ltcg_holding_days: int = Field(ge=1, default=365)
    stt_deductible_in_cg: bool = False


class CashSleeveTaxConfig(StrictModel):
    annual_yield: float = Field(ge=0, default=0.065)
    slab_rate: float = Field(ge=0, le=1.0, default=0.30)


class TaxConfig(StrictModel):
    effective_fy: str
    capital_gains: CapitalGainsTaxConfig = Field(default_factory=CapitalGainsTaxConfig)
    cash_sleeve: CashSleeveTaxConfig = Field(default_factory=CashSleeveTaxConfig)


class G1ResearchGateConfig(StrictModel):
    min_history_years: int = Field(ge=1, default=15)
    min_excess_cagr_vs_benchmark_pct: float = 2.0
    holdout_max_lag_vs_benchmark_pct: float = 1.0
    min_excess_cagr_vs_momentum_fund_pct: float = 1.0
    max_drawdown_pct: float = Field(gt=0, default=35.0)
    stress_max_drawdown_pct: float = Field(gt=0, default=40.0)
    random_rank_seeds: int = Field(ge=1, default=1000)
    random_rank_min_percentile: float = Field(gt=0, le=100.0, default=95.0)
    plateau_min_neighbour_share: float = Field(gt=0, le=1.0, default=0.70)
    plateau_tolerance_cagr_pct: float = Field(gt=0, default=1.5)
    max_single_year_excess_share: float = Field(gt=0, le=1.0, default=0.25)
    bootstrap_draws: int = Field(ge=100, default=5000)
    bootstrap_confidence_pct: float = Field(gt=0, lt=100.0, default=90.0)
    min_deflated_sharpe_prob: float = Field(gt=0, le=1.0, default=0.90)
    max_pbo: float = Field(ge=0, le=1.0, default=0.30)


class G2PaperGateConfig(StrictModel):
    min_months: int = Field(ge=1, default=6)
    min_rebalances: int = Field(ge=1, default=6)
    require_zero_unexplained_sheet_diffs: bool = True


class G3SmallLiveGateConfig(StrictModel):
    capital_fraction: float = Field(gt=0, le=1.0, default=0.25)
    min_rebalances: int = Field(ge=1, default=3)
    max_cost_slippage_multiple: float = Field(gt=0, default=1.5)
    min_sheet_adherence: float = Field(gt=0, le=1.0, default=0.95)


class ScaleStageConfig(StrictModel):
    capital_fraction: float = Field(gt=0, le=1.0)
    min_rebalances: int = Field(ge=1)


class G4ScaleGateConfig(StrictModel):
    stages: list[ScaleStageConfig]


class KillSwitchesConfig(StrictModel):
    live_drawdown_halt_pct: float = Field(gt=0, default=15.0)
    twelve_month_underperformance_review_pct: float = Field(gt=0, default=10.0)


class GatesConfig(StrictModel):
    g1_research: G1ResearchGateConfig = Field(default_factory=G1ResearchGateConfig)
    g2_paper: G2PaperGateConfig = Field(default_factory=G2PaperGateConfig)
    g3_small_live: G3SmallLiveGateConfig = Field(default_factory=G3SmallLiveGateConfig)
    g4_scale: G4ScaleGateConfig
    kill_switches: KillSwitchesConfig = Field(default_factory=KillSwitchesConfig)


class UniverseStrategyConfig(StrictModel):
    series: list[str] = Field(default_factory=lambda: ["EQ"])
    min_history_sessions: int = Field(ge=1, default=252)
    min_median_traded_value_cr: float = Field(ge=0, default=5.0)
    min_price: float = Field(ge=0, default=50.0)
    pool_size: int = Field(ge=1, default=300)
    exclude_if_circuit_sessions_last20_at_least: int = Field(ge=1, default=3)
    jump_guard_pct: float = Field(gt=0, default=40.0)


class ScoreStrategyConfig(StrictModel):
    lookbacks_sessions: list[int] = Field(default_factory=lambda: [126, 252])
    weights: list[float] = Field(default_factory=lambda: [0.5, 0.5])
    vol_window_sessions: int = Field(ge=20, default=252)
    winsor_z: float = Field(gt=0, default=3.0)
    skip_recent_sessions: int = Field(ge=0, default=0)

    @model_validator(mode="after")
    def _validate_weights_match_lookbacks(self) -> ScoreStrategyConfig:
        if len(self.lookbacks_sessions) != len(self.weights):
            raise ValueError("lookbacks_sessions and weights must have equal length")
        if abs(sum(self.weights) - 1.0) > 1e-9:
            raise ValueError("score.weights must sum to 1.0")
        return self


class SelectionStrategyConfig(StrictModel):
    n: int = Field(ge=1, default=20)
    buffer_multiple: float = Field(ge=1.0, default=2.0)
    sma_filter_sessions: int = Field(ge=1, default=200)
    min_pct_of_52w_high: float = Field(gt=0, le=1.0, default=0.75)


class WeightsStrategyConfig(StrictModel):
    scheme: Literal["equal"] = "equal"
    max_weight: float = Field(gt=0, le=1.0, default=0.08)
    trim_above: float = Field(gt=0, le=1.0, default=0.12)
    sector_cap: float = Field(gt=0, le=1.0, default=0.30)


class OverlayStrategyConfig(StrictModel):
    enabled: bool = True
    use_breadth: bool = True
    trend_index: str = "NIFTY_500"
    trend_sma_sessions: int = Field(ge=1, default=200)
    trend_band_pct: float = Field(ge=0, default=2.0)
    breadth_min_pct: float = Field(ge=0, le=100.0, default=40.0)
    crash_guard: bool = False


class RiskStrategyConfig(StrictModel):
    catastrophic_stop_atr: float | None = Field(default=None, gt=0)
    dd_ladder: list[tuple[float, float]] = Field(default_factory=lambda: [(10.0, 0.5), (15.0, 0.0)])
    resume_after_sessions: int = Field(ge=0, default=20)
    monthly_loss_freeze_pct: float = Field(gt=0, default=8.0)
    max_order_pct_of_median_value: float = Field(gt=0, default=2.0)


class RebalanceStrategyConfig(StrictModel):
    frequency: Literal["monthly", "quarterly"] = "monthly"
    order_type: Literal["limit_at_open", "market_at_open"] = "limit_at_open"
    limit_tolerance_pct: float = Field(ge=0, default=0.5)
    tax_defer_window_days: int = Field(ge=0, default=30)


class StrategyMomentumBody(StrictModel):
    universe: UniverseStrategyConfig
    score: ScoreStrategyConfig
    selection: SelectionStrategyConfig
    weights: WeightsStrategyConfig
    overlay: OverlayStrategyConfig
    risk: RiskStrategyConfig
    rebalance: RebalanceStrategyConfig


class StrategyBundleConfig(StrictModel):
    strategy_momentum: StrategyMomentumBody
    costs_ref: Path = Path("config/costs.yaml")
    tax_ref: Path = Path("config/tax.yaml")
    gates_ref: Path = Path("config/gates.yaml")


class ResolvedAppConfig(StrictModel):
    """Complete validated runtime configuration plus its deterministic SHA-256 hash."""

    base: BaseConfig
    strategy: StrategyBundleConfig
    costs: CostsConfig
    tax: TaxConfig
    gates: GatesConfig

    def canonical_hash(self) -> str:
        payload = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _load_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise TypeError(f"Expected YAML mapping in {path}")
    return data


def _resolve_ref(repo_root: Path, ref: Path) -> Path:
    return ref if ref.is_absolute() else (repo_root / ref)


def load_config(
    repo_root: str | Path,
    strategy_path: str | Path = Path("config/strategies/momentum_v1.yaml"),
    base_path: str | Path = Path("config/base.yaml"),
) -> ResolvedAppConfig:
    """Load, validate, and cross-link all YAML configs under ``repo_root``."""
    root = Path(repo_root).resolve()
    base = BaseConfig.model_validate(_load_yaml(_resolve_ref(root, Path(base_path))))
    strategy = StrategyBundleConfig.model_validate(
        _load_yaml(_resolve_ref(root, Path(strategy_path)))
    )
    costs = CostsConfig.model_validate(_load_yaml(_resolve_ref(root, strategy.costs_ref)))
    tax = TaxConfig.model_validate(_load_yaml(_resolve_ref(root, strategy.tax_ref)))
    gates = GatesConfig.model_validate(_load_yaml(_resolve_ref(root, strategy.gates_ref)))
    return ResolvedAppConfig(base=base, strategy=strategy, costs=costs, tax=tax, gates=gates)
