"""Phase 2 evaluation, 4-pillar telemetry, and API validation tests."""

from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path
from typing import Any

import pandas as pd

from routeiq.api import app
from routeiq.metrics import (
    ABLATIONS,
    BASELINES,
    SYNTHETIC_LABEL,
    compute_ci95,
    run_benchmark,
)


def _asgi_request(
    asgi_app: Any,
    method: str,
    path: str,
    json_body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Invoke the FastAPI ASGI app directly without requiring httpx/TestClient."""
    raw_body = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
    headers = [(b"content-type", b"application/json")] if json_body is not None else []
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }
    sent_body = False
    status_code = 500
    chunks: list[bytes] = []

    async def receive() -> dict[str, Any]:
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": raw_body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = int(message["status"])
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    asyncio.run(asgi_app(scope, receive, send))
    payload = json.loads(b"".join(chunks).decode("utf-8"))
    return status_code, payload


def test_compute_ci95_math_accuracy():
    vals = [10.0 + (i % 5) for i in range(30)]
    ci = compute_ci95(vals)
    assert ci["n"] == 30
    assert math.isclose(ci["mean"], 12.0, abs_tol=1e-4)
    assert ci["ci95_low"] < ci["mean"] < ci["ci95_high"]
    # For df=29, t_crit = 2.0452; std of 6 repeats of [10,11,12,13,14]
    expected_half = 2.0452 * (ci["std"] / math.sqrt(30))
    assert math.isclose(ci["ci95_half_width"], expected_half, abs_tol=1e-3)


def test_four_pillar_schema_baselines_ablations_and_synthetic_label(tmp_path: Path):
    json_out = tmp_path / "metrics.json"
    csv_out = tmp_path / "summary.csv"

    # Use 5 seeds in unit test for speed while verifying exact 4-pillar & CI schema
    payload = run_benchmark(
        num_seeds=5,
        base_seed=100,
        requests_per_seed=15,
        output_json=json_out,
        output_csv=csv_out,
    )

    # Synthetic data label enforced everywhere
    assert payload["data_label"] == SYNTHETIC_LABEL
    assert SYNTHETIC_LABEL in payload["benchmark_label"]
    assert payload["synthetic"] is True
    assert payload["confidence_level"] == 0.95

    # All 5 baselines present
    assert set(payload["baselines"].keys()) == set(BASELINES)
    # All 4 component ablations present
    assert set(payload["ablation_details"].keys()) == set(ABLATIONS)

    expected_pillars = {
        "performance": {
            "search_p50_latency_ms",
            "search_p95_latency_ms",
            "search_p99_latency_ms",
            "supplier_rpm_utilization_pct",
            "rpm_throttle_count",
        },
        "ai_ml": {
            "duplicate_precision",
            "duplicate_recall",
            "false_merge_count",
            "best_offer_coverage_recall",
            "bandit_adaptation_score",
        },
        "engineering": {
            "timeout_rate_pct",
            "circuit_breaker_trips",
            "failover_recovery_rate_pct",
            "api_key_failover_count",
            "cache_hit_rate_pct",
        },
        "business": {
            "supplier_calls_saved_pct",
            "look_to_book_ratio",
            "conversion_rate_pct",
            "expected_net_contribution_per_1k_searches",
            "kept_margin_pct",
        },
    }

    for group_dict in (payload["baselines"], payload["ablation_details"]):
        for variant, entry in group_dict.items():
            assert entry["data_label"] == SYNTHETIC_LABEL
            pillars = entry["pillars"]
            assert set(pillars.keys()) == set(expected_pillars.keys())
            for pillar_name, expected_keys in expected_pillars.items():
                assert set(pillars[pillar_name].keys()) == expected_keys
                for metric_key, ci_obj in pillars[pillar_name].items():
                    assert {"mean", "std", "ci95_low", "ci95_high", "n"}.issubset(ci_obj.keys())
                    assert ci_obj["ci95_low"] <= ci_obj["mean"] <= ci_obj["ci95_high"]

    # Ablation integrity: no_failover has 0% recovery, routeiq_full has >50% calls saved
    assert payload["ablation_details"]["no_failover"]["pillars"]["engineering"]["failover_recovery_rate_pct"]["mean"] == 0.0
    assert payload["baselines"]["routeiq_full"]["pillars"]["business"]["supplier_calls_saved_pct"]["mean"] > 50.0

    # Per-supplier performance matrix (16 suppliers)
    matrix = payload["supplier_matrix"]
    assert len(matrix) == 16
    required_sup_keys = {
        "data_label",
        "supplier_id",
        "rpm_limit",
        "live_rpm_avg",
        "rpm_utilization_pct",
        "p50_latency_ms",
        "p95_latency_ms",
        "timeout_rate_pct",
        "win_rate_pct",
        "look_to_book_ratio",
        "avg_net_margin",
        "contract_floor_pct",
        "actual_exposure_pct",
        "contract_floor_status",
    }
    for row in matrix:
        assert required_sup_keys.issubset(row.keys())
        assert row["data_label"] == SYNTHETIC_LABEL
        assert row["contract_floor_status"] in {"MET", "BREACHED", "N/A"}

    # CSV exported with synthetic label
    assert csv_out.exists()
    df = pd.read_csv(csv_out)
    assert len(df) == len(BASELINES)
    assert set(df["data_label"].unique()) == {SYNTHETIC_LABEL}


def test_api_metrics_not_generated_and_ready_and_admin_config_validation(tmp_path: Path):
    # 1) Missing metrics file returns structured not_generated_yet state (no 500 crash)
    missing_path = tmp_path / "does_not_exist.json"
    app.state.metrics_path = missing_path
    status_missing, body_missing = _asgi_request(app, "GET", "/api/metrics")
    assert status_missing == 200
    assert body_missing["status"] == "not_generated_yet"
    assert body_missing["data_label"] == SYNTHETIC_LABEL

    # 2) Present metrics file returns ready payload cleanly
    ready_path = tmp_path / "metrics.json"
    run_benchmark(
        num_seeds=2,
        base_seed=42,
        requests_per_seed=10,
        output_json=ready_path,
        output_csv=tmp_path / "summary.csv",
    )
    app.state.metrics_path = ready_path
    status_ready, body_ready = _asgi_request(app, "GET", "/api/metrics")
    assert status_ready == 200
    assert body_ready["status"] == "ready"
    assert body_ready["data_label"] == SYNTHETIC_LABEL
    assert "pillars" in body_ready
    assert "supplier_matrix" in body_ready

    # Restore default path
    if hasattr(app.state, "metrics_path"):
        delattr(app.state, "metrics_path")

    # 3) /api/admin/config accepts valid config
    status_ok, body_ok = _asgi_request(
        app,
        "POST",
        "/api/admin/config",
        json_body={
            "top_k": 4,
            "epsilon": 0.15,
            "min_margin_pct": 0.10,
            "max_premium_ratio": 1.12,
            "similarity_threshold": 0.65,
            "cache_ttl_seconds": 90.0,
            "cooldown_steps": 3,
            "default_strategy": "lgbm_epsilon_greedy",
        },
    )
    assert status_ok == 200
    assert body_ok["config"]["top_k"] == 4

    # 4) /api/admin/config rejects out-of-range values with HTTP 422
    for bad_payload in (
        {"top_k": 99},
        {"top_k": 0},
        {"epsilon": 0.95},
        {"epsilon": -0.1},
        {"min_margin_pct": 0.99},
        {"max_premium_ratio": 0.5},
        {"cache_ttl_seconds": 1.0},
        {"default_strategy": "invalid_strategy"},
    ):
        status_bad, _ = _asgi_request(app, "POST", "/api/admin/config", json_body=bad_payload)
        assert status_bad == 422, f"Expected 422 for {bad_payload}, got {status_bad}"

    # 5) /api/search returns ranked offers + routing + dedup telemetry
    status_search, s_body = _asgi_request(
        app,
        "POST",
        "/api/search",
        json_body={"hotel_id": "HTL_BLR_001", "adults": 2, "anchor_price": 150.0},
    )
    assert status_search == 200
    assert s_body["data_label"] == SYNTHETIC_LABEL
    assert len(s_body["routing"]["selected_suppliers"]) == 4
    assert len(s_body["ranked_offers"]) == 4
