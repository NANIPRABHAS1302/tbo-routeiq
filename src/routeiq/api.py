"""FastAPI service for TBO RouteIQ Round 2 prototype (SYNTHETIC_PROTOTYPE_BENCHMARK)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import uuid

from fastapi import FastAPI, HTTPException
import numpy as np
from pydantic import BaseModel, Field

from routeiq import BENCHMARK_LABEL, __version__
from routeiq.auth import ResilientSupplierKeyManager
from routeiq.cache_failover import FailoverCacheStore
from routeiq.dedup import deduplicate_offers
from routeiq.metrics import SYNTHETIC_LABEL, load_metrics, run_benchmark
from routeiq.models import BookingRequest, BookingResponse, Offer, RankedOffer, SearchRequest
from routeiq.ranker import rank_offers
from routeiq.rate_limiter import SupplierRateLimiter
from routeiq.router import SupplierRouter
from routeiq.simulator import (
    _generate_ground_truth_outcomes,
    build_supplier_profiles,
    run_simulation,
)

app = FastAPI(
    title="TBO RouteIQ API",
    version=__version__,
    description=f"Multi-supplier optimization prototype — {SYNTHETIC_LABEL} ({BENCHMARK_LABEL})",
)

METRICS_JSON_PATH = Path("data/outputs/metrics.json")

_profiles = build_supplier_profiles(num_suppliers=16, seed=42)
_supplier_ids = [p.supplier_id for p in _profiles]
_rate_limiter = SupplierRateLimiter(
    supplier_ids=_supplier_ids,
    per_supplier_rpm={p.supplier_id: p.rpm_limit for p in _profiles},
)
_key_manager = ResilientSupplierKeyManager()
_router = SupplierRouter(
    supplier_ids=_supplier_ids,
    top_k=5,
    epsilon=0.12,
    seed=42,
    priors={p.supplier_id: p.base_reliability for p in _profiles},
    rate_limiter=_rate_limiter,
)
_store = FailoverCacheStore(ttl_seconds=120.0)


class AdminConfig(BaseModel):
    top_k: int = Field(default=5, ge=1, le=16)
    epsilon: float = Field(default=0.12, ge=0.0, le=0.35)
    min_margin_pct: float = Field(default=0.08, ge=0.0, le=0.60)
    max_premium_ratio: float = Field(default=1.08, ge=1.0, le=2.0)
    customer_price_cap: float | None = Field(default=None, gt=0.0)
    similarity_threshold: float = Field(default=0.62, ge=0.30, le=0.99)
    cache_ttl_seconds: float = Field(default=120.0, ge=5.0, le=600.0)
    cooldown_steps: int = Field(default=4, ge=1, le=20)
    default_strategy: str = Field(
        default="lgbm_epsilon_greedy",
        pattern=r"^(all_suppliers|random_k|static_top_k|lgbm_epsilon_greedy)$",
    )


_admin_config = AdminConfig()


class SimulateParams(BaseModel):
    seed: int = 42
    requests_per_scenario: int = Field(default=60, ge=10, le=500)
    top_k: int = Field(default=5, ge=1, le=16)
    epsilon: float = Field(default=0.12, ge=0.0, le=1.0)


class RankParams(BaseModel):
    offers: list[Offer]
    anchor_price: float | None = None
    max_premium_ratio: float | None = 1.08
    enable_soft_penalty: bool = True


class SearchApiRequest(BaseModel):
    request_id: str | None = None
    hotel_id: str = "HTL_BLR_001"
    check_in: str = "2027-02-15"
    check_out: str = "2027-02-17"
    adults: int = Field(default=2, ge=1, le=10)
    children_ages: list[int] = Field(default_factory=list)
    currency: str = "INR"
    scenario: str = "normal_replay"
    strategy: str | None = None
    anchor_price: float | None = Field(default=150.0, gt=0.0)
    seed: int = 42


def _get_metrics_path() -> Path:
    return getattr(app.state, "metrics_path", METRICS_JSON_PATH)


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "version": __version__,
        "data_label": SYNTHETIC_LABEL,
        "benchmark_label": BENCHMARK_LABEL,
        "synthetic": True,
    }


@app.post("/simulate")
def simulate(params: SimulateParams) -> dict[str, Any]:
    return run_simulation(
        seed=params.seed,
        requests_per_scenario=params.requests_per_scenario,
        top_k=params.top_k,
        epsilon=params.epsilon,
    )


@app.post("/rank", response_model=list[RankedOffer])
def rank(params: RankParams) -> list[RankedOffer]:
    return rank_offers(
        params.offers,
        anchor_price=params.anchor_price,
        max_premium_ratio=params.max_premium_ratio,
        enable_soft_penalty=params.enable_soft_penalty,
    )


@app.post("/book", response_model=BookingResponse)
@app.post("/api/book", response_model=BookingResponse)
def book(req: BookingRequest) -> BookingResponse:
    return _store.book_with_safeguards(req)


@app.get("/metrics")
def metrics() -> dict[str, Any]:
    try:
        return load_metrics(_get_metrics_path())
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/metrics")
def api_metrics() -> dict[str, Any]:
    """Return data/outputs/metrics.json cleanly, or a structured not_generated_yet state."""
    path = _get_metrics_path()
    if not Path(path).exists():
        return {
            "status": "not_generated_yet",
            "data_label": SYNTHETIC_LABEL,
            "synthetic": True,
            "metrics_path": str(path),
            "message": "Benchmark metrics have not been generated yet. Run `python -m routeiq.metrics`.",
        }
    data = load_metrics(path)
    return {
        "status": "ready",
        **data,
    }


@app.post("/api/search")
def api_search(req: SearchApiRequest) -> dict[str, Any]:
    """Run live synthetic search through RouteIQ router, dedup, ranker, and cache."""
    req_id = req.request_id or f"srch-{uuid.uuid4().hex[:10]}"
    strategy = req.strategy or _admin_config.default_strategy
    search_req = SearchRequest(
        request_id=req_id,
        hotel_id=req.hotel_id,
        check_in=req.check_in,
        check_out=req.check_out,
        adults=req.adults,
        children_ages=req.children_ages,
        currency=req.currency,
        scenario=req.scenario,
        anchor_price=req.anchor_price,
    )
    decision = _router.select_suppliers(
        search_req,
        strategy=strategy,
        top_k=_admin_config.top_k,
        consume_rpm=True,
    )
    rng = np.random.default_rng(req.seed)
    gt = _generate_ground_truth_outcomes(rng, search_req, _profiles, step_idx=0, total_steps=10)

    selected_offers: list[Offer] = []
    for sid in decision.selected_suppliers:
        outcome = gt[sid]
        if outcome.http_status in (401, 429):
            _key_manager.report_http_status(sid, outcome.http_status)
        selected_offers.append(outcome.offer)
        _store.put_offer(outcome.offer)

    dedup_res = deduplicate_offers(
        selected_offers,
        similarity_threshold=_admin_config.similarity_threshold,
        enforce_hard_compatibility=True,
    )
    ranked = rank_offers(
        selected_offers,
        anchor_price=req.anchor_price,
        max_premium_ratio=_admin_config.max_premium_ratio,
        min_margin_pct=_admin_config.min_margin_pct,
        customer_price_cap=_admin_config.customer_price_cap,
    )
    return {
        "data_label": SYNTHETIC_LABEL,
        "synthetic": True,
        "request_id": req_id,
        "routing": decision.model_dump(),
        "dedup": {
            "backend": dedup_res.backend,
            "total_offers": dedup_res.total_offers,
            "unique_clusters": dedup_res.unique_clusters,
            "true_duplicate_count": dedup_res.true_duplicate_count,
            "false_merge_count": dedup_res.false_merge_count,
            "incompatible_merge_attempts": dedup_res.incompatible_merge_attempts,
        },
        "ranked_offers": [r.model_dump() for r in ranked],
    }


@app.get("/api/admin/config")
def get_admin_config() -> dict[str, Any]:
    return {
        "data_label": SYNTHETIC_LABEL,
        "config": _admin_config.model_dump(),
    }


@app.post("/api/admin/config")
@app.put("/api/admin/config")
def update_admin_config(cfg: AdminConfig) -> dict[str, Any]:
    """Validate and apply runtime RouteIQ parameters; invalid ranges return HTTP 422."""
    global _admin_config
    _admin_config = cfg
    _router.top_k = cfg.top_k
    _router.epsilon = cfg.epsilon
    _router.cooldown_steps = cfg.cooldown_steps
    _store.ttl_seconds = cfg.cache_ttl_seconds
    return {
        "status": "updated",
        "data_label": SYNTHETIC_LABEL,
        "config": _admin_config.model_dump(),
    }
