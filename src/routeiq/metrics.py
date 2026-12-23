"""Single source of truth for TBO RouteIQ metrics export (JSON + CSV)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd

from routeiq import BENCHMARK_LABEL


def build_metrics_payload(
    *,
    seed: int,
    num_suppliers: int,
    requests_per_scenario: int,
    rows: list[dict[str, Any]],
    ablations: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "benchmark_label": BENCHMARK_LABEL,
        "synthetic": True,
        "seed": seed,
        "num_suppliers": num_suppliers,
        "requests_per_scenario": requests_per_scenario,
        "results": rows,
        "ablations": ablations,
    }


def export_metrics(
    payload: dict[str, Any],
    *,
    json_path: str | Path = "data/outputs/metrics.json",
    csv_path: str | Path = "data/outputs/summary.csv",
) -> tuple[Path, Path]:
    jpath = Path(json_path)
    cpath = Path(csv_path)
    jpath.parent.mkdir(parents=True, exist_ok=True)
    cpath.parent.mkdir(parents=True, exist_ok=True)

    with jpath.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    df = pd.DataFrame(payload.get("results", []))
    df.to_csv(cpath, index=False)
    return jpath, cpath


def load_metrics(json_path: str | Path = "data/outputs/metrics.json") -> dict[str, Any]:
    path = Path(json_path)
    if not path.exists():
        raise FileNotFoundError(f"Metrics file not found: {path}. Run `python -m routeiq.simulator` first.")
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)
