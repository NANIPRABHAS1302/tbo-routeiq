"""FastAPI service for TBO RouteIQ Round 2 prototype (SYNTHETIC)."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from routeiq import BENCHMARK_LABEL, __version__
from routeiq.cache_failover import FailoverCacheStore
from routeiq.metrics import load_metrics
from routeiq.models import BookingRequest, BookingResponse, Offer, RankedOffer
from routeiq.ranker import rank_offers
from routeiq.simulator import run_simulation

app = FastAPI(
    title="TBO RouteIQ API",
    version=__version__,
    description=f"Multi-supplier optimization prototype — {BENCHMARK_LABEL}",
)

_store = FailoverCacheStore(ttl_seconds=120.0)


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


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "version": __version__,
        "benchmark_label": BENCHMARK_LABEL,
        "synthetic": True,
    }


@app.post("/simulate")
def simulate(params: SimulateParams) -> dict:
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
def book(req: BookingRequest) -> BookingResponse:
    return _store.book_with_safeguards(req)


@app.get("/metrics")
def metrics() -> dict:
    try:
        return load_metrics("data/outputs/metrics.json")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
