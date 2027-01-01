"""Fail-closed daily data quality gate (§6.3, §6.9)."""

from stocksage.quality.checks import CheckResult, QualityReport, run_quality_gate

__all__ = ["CheckResult", "QualityReport", "run_quality_gate"]
