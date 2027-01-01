"""Pre-registered research hypothesis registry and append-only trial log (§4.3)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import yaml


def load_registry(registry_path: str | Path) -> dict:
    path = Path(registry_path)
    if not path.exists():
        return {"pre_registered_hypotheses": [], "parameter_grid": {}, "trials": []}
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        return {"pre_registered_hypotheses": [], "parameter_grid": {}, "trials": []}
    data.setdefault("trials", [])
    return data


def append_trial(
    registry_path: str | Path,
    *,
    run_id: str,
    hypothesis_id: str,
    split: str,
    variant_label: str,
    config_hash: str,
    data_hash: str,
    git_commit: str,
    metrics: dict[str, float],
    gate_passed: bool,
    notes: str = "",
) -> int:
    """Append one completed trial (pass or fail) to ``research/registry.yaml``; return total trial count."""
    path = Path(registry_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = load_registry(path)
    entry = {
        "run_id": run_id,
        "recorded_at": datetime.now(UTC).isoformat(),
        "hypothesis_id": hypothesis_id,
        "split": split,
        "variant": variant_label,
        "git_commit": git_commit,
        "config_hash": config_hash,
        "data_hash": data_hash,
        "metrics": {k: round(float(v), 4) for k, v in metrics.items()},
        "gate_passed": bool(gate_passed),
        "notes": notes,
    }
    data["trials"].append(entry)
    tmp = path.with_suffix(".yaml.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(data, fh, sort_keys=False)
    tmp.replace(path)
    return len(data["trials"])
