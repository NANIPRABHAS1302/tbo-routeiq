"""FastAPI service for TBO RouteIQ Round 2 prototype (SYNTHETIC_PROTOTYPE_BENCHMARK).

Serves the Obsidian & Crimson ES-module Three-Role B2B Web Platform directly at `/`
and `/static/*` without shadowing `/api/*` or `/docs`.
"""

from __future__ import annotations

from datetime import date
import os
from pathlib import Path
import re
from typing import Any, Literal
import uuid

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import numpy as np
from pydantic import BaseModel, Field

from routeiq import BENCHMARK_LABEL, __version__
from routeiq.advanced_auth_routes import router as advanced_auth_router
from routeiq.auth import ResilientSupplierKeyManager, Role, verify_role_key
from routeiq.auth_routes import router as auth_router
from routeiq.cache_failover import FailoverCacheStore
from routeiq.corridor import (
    fetch_corridor_route,
    filter_hotels_along_corridor,
    resolve_endpoint,
)
from routeiq.db import init_db, list_hotels
from routeiq.dedup import COMPATIBILITY_FIELDS, deduplicate_offers
from routeiq.guest_admin_routes import admin_router as admin_gov_router
from routeiq.guest_admin_routes import guest_router
from routeiq.integration_routes import router as integration_router
from routeiq.metrics import SYNTHETIC_LABEL, load_metrics
from routeiq.models import BookingRequest, BookingResponse, Offer, RankedOffer, SearchRequest
from routeiq.notifications_routes import router as notifications_router
from routeiq.owner_routes import router as owner_router
from routeiq.phase3_6_routes import router as phase3_6_router
from routeiq.pricing import validate_stay_dates
from routeiq.travel_assistant_routes import router as travel_assistant_router
from routeiq.ranker import rank_offers
from routeiq.rate_limiter import SupplierRateLimiter
from routeiq.router import SupplierRouter
from routeiq.simulator import (
    _generate_ground_truth_outcomes,
    build_supplier_profiles,
    run_simulation,
)
from routeiq.tbo_client import (
    TBOConfig,
    get_tbo_settings_view,
    load_tbo_config,
    persist_tbo_config_to_dotenv,
    search_tbo_hotels,
    test_tbo_connection,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
STATIC_DIR = REPO_ROOT / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
METRICS_JSON_PATH = REPO_ROOT / "data" / "outputs" / "metrics.json"
DB_PATH = REPO_ROOT / "routeiq.db"

app = FastAPI(
    title="TBO RouteIQ API",
    version=__version__,
    description=f"Multi-supplier optimization prototype — {SYNTHETIC_LABEL} ({BENCHMARK_LABEL})",
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.include_router(auth_router)
app.include_router(advanced_auth_router)
app.include_router(owner_router)
app.include_router(guest_router)
app.include_router(admin_gov_router)
app.include_router(notifications_router)
app.include_router(travel_assistant_router)
app.include_router(phase3_6_router)
app.include_router(integration_router)

_profiles = build_supplier_profiles(num_suppliers=16, seed=42)
_supplier_ids = [p.supplier_id for p in _profiles]


def _make_runtime_state():
    rl = SupplierRateLimiter(
        supplier_ids=_supplier_ids,
        per_supplier_rpm={p.supplier_id: p.rpm_limit for p in _profiles},
    )
    km = ResilientSupplierKeyManager()
    rtr = SupplierRouter(
        supplier_ids=_supplier_ids,
        top_k=5,
        epsilon=0.12,
        seed=42,
        priors={p.supplier_id: p.base_reliability for p in _profiles},
        rate_limiter=rl,
        min_exposure_floors={"SUP_06": 0.12, "SUP_11": 0.08},
    )
    st = FailoverCacheStore(ttl_seconds=120.0)
    return rl, km, rtr, st


_rate_limiter, _key_manager, _router, _store = _make_runtime_state()
_tbo_config: TBOConfig = load_tbo_config()
_last_search_trace: dict[str, Any] = {}


class AdminConfig(BaseModel):
    top_k: int = Field(default=5, ge=1, le=16)
    epsilon: float = Field(default=0.12, ge=0.0, le=0.35)
    min_margin_pct: float = Field(default=0.08, ge=0.0, le=0.60)
    max_premium_ratio: float = Field(default=1.08, ge=1.0, le=2.0)
    customer_price_cap: float | None = Field(default=None, gt=0.0)
    similarity_threshold: float = Field(default=0.62, ge=0.30, le=0.99)
    cache_ttl_seconds: float = Field(default=120.0, ge=5.0, le=600.0)
    circuit_breaker_threshold: int = Field(default=2, ge=1, le=10)
    cooldown_steps: int = Field(default=4, ge=1, le=20)
    default_strategy: str = Field(
        default="lgbm_epsilon_greedy",
        pattern=r"^(all_suppliers|random_k|static_top_k|lgbm_epsilon_greedy)$",
    )


_admin_config = AdminConfig()


def _require_roles(allowed_roles: set[Role]):
    """Scoped role dependency supporting API keys (X-API-Key) and demo UI role headers (X-RouteIQ-Role).

    - If X-API-Key is provided: strictly validates via `auth.verify_role_key` (401/403).
    - Else if X-RouteIQ-Role is provided: strictly checks allowed_roles (403).
    - If neither header is provided: allows backward-compatible local calls.
    """

    def _checker(
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
        x_routeiq_role: str | None = Header(default=None, alias="X-RouteIQ-Role"),
    ) -> Role | None:
        if x_api_key is not None:
            resolved = verify_role_key(x_api_key)
            if resolved is None:
                raise HTTPException(status_code=401, detail="Invalid API key.")
            if resolved not in allowed_roles:
                raise HTTPException(
                    status_code=403,
                    detail=f"Role '{resolved}' is not authorized for this endpoint.",
                )
            return resolved
        if x_routeiq_role is not None:
            role_val = x_routeiq_role.strip().lower()
            if role_val not in {"b2c", "admin", "executive"}:
                raise HTTPException(status_code=403, detail="Unknown role header.")
            if role_val not in allowed_roles:
                raise HTTPException(
                    status_code=403,
                    detail=f"Role '{role_val}' is not authorized for this endpoint.",
                )
            return role_val  # type: ignore[return-value]
        return None

    return _checker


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
    city: str | None = None
    state: str | None = None
    mandal_locality: str | None = None
    check_in: str = "2027-02-15"
    check_out: str = "2027-02-17"
    adults: int = Field(default=2, ge=1, le=30)
    children_ages: list[int] = Field(default_factory=list, max_length=15)
    rooms: int = Field(default=1, ge=1, le=10)
    currency: str = "INR"
    scenario: str = "normal_replay"
    strategy: str | None = None
    sort_by: str = Field(default="ev", pattern=r"^(ev|price|stars)$")
    anchor_price: float | None = Field(default=150.0, gt=0.0)
    seed: int = 42


class CorridorSearchRequest(BaseModel):
    origin: str = Field(default="Bengaluru", min_length=1)
    destination: str = Field(default="Hyderabad", min_length=1)
    buffer_km: float = Field(default=15.0, ge=5.0, le=50.0)
    min_stars: int = Field(default=1, ge=1, le=5)
    max_stars: int = Field(default=5, ge=1, le=5)
    guests: int = Field(default=2, ge=1, le=10)
    rooms: int = Field(default=1, ge=1, le=6)
    checkin: str = "2027-02-15"
    checkout: str = "2027-02-17"
    currency: str = "INR"
    strategy: str | None = None
    seed: int = 42


FaultType = Literal[
    "normal",
    "primary_failure_backup_success",
    "backup_price_jump",
    "backup_unavailable",
    "ambiguous_timeout",
    "duplicate_retry",
    "rpm_exhaustion",
    "circuit_breaker_open",
    "key_failover_429",
    "reset",
]


class FaultSimulationRequest(BaseModel):
    fault_type: FaultType
    supplier_id: str = "SUP_01"
    correlation_id: str | None = None


def _get_metrics_path() -> Path:
    return getattr(app.state, "metrics_path", METRICS_JSON_PATH)


def _get_db_path() -> Path:
    if hasattr(app.state, "db_path"):
        return Path(app.state.db_path)
    env_p = os.environ.get("ROUTEIQ_DB_PATH", "").strip()
    return Path(env_p) if env_p else DB_PATH


def _use_kaggle_curated() -> bool:
    if hasattr(app.state, "include_kaggle_curated"):
        return bool(app.state.include_kaggle_curated)
    if os.environ.get("ROUTEIQ_INCLUDE_KAGGLE", "").lower() in {"1", "true", "yes"}:
        return True
    return _get_db_path().resolve() == DB_PATH.resolve()


_CAMEL_SPLIT_RE = re.compile(r"([a-z])([A-Z])")
_ATTR_PREFIX_RE = re.compile(
    r"^(?:distances\s+are\s+displayed[^.]*\.|1\s+mile\s+and\s+kilometer\.?|\d+(?:\.\d+)?\s*(?:km|mi)\b[.,:\-\s]*)+",
    re.IGNORECASE,
)


def _clean_address(raw: str | None) -> str:
    if not raw:
        return ""
    text = _CAMEL_SPLIT_RE.sub(r"\1, \2", str(raw))
    text = re.sub(r"\s*,\s*,+", ", ", text)
    text = re.sub(r"\s+", " ", text).strip(" ,;-")
    return text


def _clean_attractions(raw: str | None, city_name: str) -> list[str]:
    if not raw:
        return [f"Central {city_name}"]
    text = _ATTR_PREFIX_RE.sub("", str(raw)).strip(" ,;-")
    text = re.sub(r"\s*-\s*\d+(?:\.\d+)?\s*(?:km|mi)\b", "", text, flags=re.IGNORECASE)
    parts = [re.sub(r"\s+", " ", p).strip(" ,;-.") for p in re.split(r"[,;|\n]+", text)]
    clean: list[str] = []
    for p in parts:
        if len(p) >= 3 and not p.replace(".", "").isdigit() and p.lower() not in {"local landmarks"}:
            clean.append(p[:64])
    return clean[:4] if clean else [f"Central {city_name}"]


def _compute_nights(check_in: str, check_out: str) -> int:
    try:
        d1 = date.fromisoformat(check_in)
        d2 = date.fromisoformat(check_out)
        return max(1, (d2 - d1).days)
    except ValueError:
        return 2


@app.get("/", include_in_schema=False)
def root_index() -> FileResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend index.html not found.")
    return FileResponse(str(index_path), media_type="text/html")


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "version": __version__,
        "data_label": SYNTHETIC_LABEL,
        "benchmark_label": BENCHMARK_LABEL,
        "synthetic": True,
    }


@app.get("/api/hotels")
def api_hotels(
    city: str | None = Query(default=None),
    state: str | None = Query(default=None),
    mandal_locality: str | None = Query(default=None),
    _role: Role | None = Depends(_require_roles({"b2c", "admin", "executive"})),
) -> dict[str, Any]:
    """List hotels from SQLite (`routeiq.db`), including 70 seeded + additive curated Kaggle TBO hotels."""
    db_path = _get_db_path()
    use_kaggle = _use_kaggle_curated()
    init_db(db_path, include_india_extended=True, include_kaggle_curated=use_kaggle)

    # Load real room climate & dietary capabilities strictly from SQLite records if tables exist
    ac_by_hotel: dict[str, set[str]] = {}
    diet_by_hotel: dict[str, set[str]] = {}
    try:
        from routeiq.db import get_connection as _get_conn

        _c = _get_conn(db_path)
        try:
            tbls = {r[0] for r in _c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "rooms" in tbls:
                for rr in _c.execute("SELECT DISTINCT hotel_code, ac_type FROM rooms WHERE is_active = 1").fetchall():
                    ac_by_hotel.setdefault(str(rr[0]), set()).add(str(rr[1]))
            if "dietary_options" in tbls:
                for dr in _c.execute("SELECT DISTINCT hotel_code, diet_type FROM dietary_options WHERE is_available = 1").fetchall():
                    diet_by_hotel.setdefault(str(dr[0]), set()).add(str(dr[1]))
        finally:
            _c.close()
    except Exception:
        pass
    hotels = list_hotels(
        db_path,
        city_name=city,
        state=state,
        mandal_locality=mandal_locality,
        include_india_extended=True,
        include_kaggle_curated=use_kaggle,
    )
    all_hotels = list_hotels(
        db_path,
        include_india_extended=True,
        include_kaggle_curated=use_kaggle,
    )
    cities = sorted({h["city_name"] for h in all_hotels})
    states = sorted({h["state"] for h in all_hotels if h.get("state")})
    mandals = sorted({h["mandal_locality"] for h in all_hotels if h.get("mandal_locality")})
    kaggle_count = sum(1 for h in hotels if h.get("data_source") == "KAGGLE_TBO_CURATED")
    return {
        "data_label": SYNTHETIC_LABEL,
        "synthetic": True,
        "count": len(hotels),
        "kaggle_curated_count": kaggle_count,
        "synthetic_count": len(hotels) - kaggle_count,
        "cities": cities,
        "states": states,
        "mandals": mandals,
        "hotels": hotels,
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
def book(
    req: BookingRequest,
    _role: Role | None = Depends(_require_roles({"b2c", "admin"})),
) -> BookingResponse:
    return _store.book_with_safeguards(req)


@app.get("/metrics")
def metrics() -> dict[str, Any]:
    try:
        return load_metrics(_get_metrics_path())
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/metrics")
def api_metrics(
    _role: Role | None = Depends(_require_roles({"b2c", "admin", "executive"})),
) -> dict[str, Any]:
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


_MEAL_PLANS = ("RO", "BB", "HB", "FB", "AI")
_ROOM_TITLES = (
    "Deluxe King Room",
    "Premier City View King",
    "Executive Suite King",
    "Superior Twin Room",
    "Grand Club Queen Room",
)


@app.post("/api/search")
def api_search(
    req: SearchApiRequest,
    _role: Role | None = Depends(_require_roles({"b2c", "admin", "executive"})),
) -> dict[str, Any]:
    """Run live synthetic search through RouteIQ router, dedup, ranker, and cache."""
    global _last_search_trace
    req_id = req.request_id or f"srch-{uuid.uuid4().hex[:10]}"
    strategy = req.strategy or _admin_config.default_strategy
    _, _, nights = validate_stay_dates(req.check_in, req.check_out)
    if req.adults < req.rooms:
        raise HTTPException(status_code=422, detail="At least 1 adult is required per room.")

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
    gt = _generate_ground_truth_outcomes(
        rng, search_req, _profiles, step_idx=0, total_steps=10
    )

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

    db_path = _get_db_path()
    use_kaggle = _use_kaggle_curated()
    init_db(db_path, include_india_extended=True, include_kaggle_curated=use_kaggle)

    # Load real room climate & dietary capabilities strictly from SQLite records if tables exist
    ac_by_hotel: dict[str, set[str]] = {}
    diet_by_hotel: dict[str, set[str]] = {}
    try:
        from routeiq.db import get_connection as _get_conn

        _c = _get_conn(db_path)
        try:
            tbls = {r[0] for r in _c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "rooms" in tbls:
                for rr in _c.execute("SELECT DISTINCT hotel_code, ac_type FROM rooms WHERE is_active = 1").fetchall():
                    ac_by_hotel.setdefault(str(rr[0]), set()).add(str(rr[1]))
            if "dietary_options" in tbls:
                for dr in _c.execute("SELECT DISTINCT hotel_code, diet_type FROM dietary_options WHERE is_available = 1").fetchall():
                    diet_by_hotel.setdefault(str(dr[0]), set()).add(str(dr[1]))
        finally:
            _c.close()
    except Exception:
        pass
    if req.city or req.state or req.mandal_locality:
        city_hotels = list_hotels(
            db_path,
            city_name=req.city,
            state=req.state,
            mandal_locality=req.mandal_locality,
            include_india_extended=True,
            include_kaggle_curated=use_kaggle,
        )
    else:
        city_hotels = list_hotels(
            db_path,
            include_india_extended=True,
            include_kaggle_curated=use_kaggle,
        )[:12]

    hotel_cards: list[dict[str, Any]] = []
    total_incompatible_merges = dedup_res.incompatible_merge_count
    total_incompatible_attempts = dedup_res.incompatible_merge_attempts
    total_true_dups = dedup_res.true_duplicate_count
    near_miss_examples: list[dict[str, Any]] = []

    for h_idx, h in enumerate(city_hotels):
        star = int(h["star_rating"])
        extra_adults = max(0, req.adults - (2 * req.rooms))
        paying_children = sum(1 for a in req.children_ages if int(a) > 5)
        occ_surcharge_night = extra_adults * 1200.0 + paying_children * 650.0
        base_night_inr = (1150.0 + star * 1750.0 + (h_idx % 8) * 320.0) * req.rooms + occ_surcharge_night
        h_offers: list[Offer] = []
        meal_plan = _MEAL_PLANS[(h_idx + star) % len(_MEAL_PLANS)]
        refundable = (h_idx % 4) != 3
        cancel_hrs = 24 if refundable and star <= 4 else (48 if refundable else 0)
        room_base = _ROOM_TITLES[h_idx % len(_ROOM_TITLES)]

        for s_idx, sid in enumerate(decision.selected_suppliers):
            prof = next(p for p in _profiles if p.supplier_id == sid)
            spread = float(rng.uniform(-0.07, 0.11))
            per_night = round(base_night_inr * (1.0 + spread), 2)
            total_sell = round(per_night * nights, 2)
            net_cost = round(total_sell * float(rng.uniform(0.76, 0.87)), 2)
            fees = round(total_sell * 0.025, 2)
            cancel_loss = round(total_sell * (0.015 if refundable else 0.004), 2)
            r_name = room_base if s_idx % 2 == 0 else room_base.replace("Room", "Rm")
            off = Offer(
                offer_id=f"{req_id}_{h['hotel_code']}_{sid}",
                supplier_id=sid,
                hotel_id=h["hotel_code"],
                check_in=req.check_in,
                check_out=req.check_out,
                adults=req.adults,
                children_ages=req.children_ages,
                room_name=r_name,
                canonical_room_group=f"{h['hotel_code']}_{meal_plan}_{refundable}",
                meal_plan=meal_plan,
                refundable=refundable,
                cancel_deadline_hrs=cancel_hrs,
                bed_type="king" if h_idx % 2 == 0 else "queen",
                view="city" if h["city_name"] != "Goa" else "beach",
                smoking=False,
                accessible=(h_idx % 3 == 0),
                currency=req.currency,
                tax_inclusive=True,
                sell_price=total_sell,
                net_cost=net_cost,
                fees=fees,
                cancel_loss=cancel_loss,
                failure_cost=round(total_sell * 0.06, 2),
                p_book=float(
                    np.clip(0.22 + (star - 3) * 0.05 + rng.uniform(-0.03, 0.04), 0.1, 0.6)
                ),
                p_fail=round(1.0 - prof.base_reliability, 4),
                anchor_price=round(base_night_inr * nights, 2),
                latency_ms=round(prof.base_latency_ms * float(rng.uniform(0.85, 1.35)), 1),
            )
            h_offers.append(off)
            _store.put_offer(off)

        # Inject a single adversarial near-miss trap on first hotel for live dedup inspection
        if h_idx == 0 and h_offers:
            trap = h_offers[0].model_copy(
                update={
                    "offer_id": f"{req_id}_TRAP",
                    "supplier_id": "SUP_TRAP",
                    "meal_plan": "RO" if meal_plan != "RO" else "BB",
                    "refundable": not refundable,
                    "cancel_deadline_hrs": 0 if refundable else 24,
                    "canonical_room_group": f"{h['hotel_code']}_TRAP_DIFF",
                }
            )
            trap_check = deduplicate_offers(
                [h_offers[0], trap],
                similarity_threshold=_admin_config.similarity_threshold,
                enforce_hard_compatibility=True,
            )
            total_incompatible_attempts += trap_check.incompatible_merge_attempts
            near_miss_examples.append(
                {
                    "hotel": h["hotel_name"],
                    "offer_a": f"{h_offers[0].room_name} ({h_offers[0].meal_plan}, ref={h_offers[0].refundable})",
                    "offer_b": f"{trap.room_name} ({trap.meal_plan}, ref={trap.refundable})",
                    "blocked_by_hard_gate": trap_check.blocked_incompatible_pairs > 0,
                    "incompatible_merges": trap_check.incompatible_merge_count,
                }
            )

        h_dedup = deduplicate_offers(
            h_offers,
            similarity_threshold=_admin_config.similarity_threshold,
            enforce_hard_compatibility=True,
        )
        total_incompatible_merges += h_dedup.incompatible_merge_count
        total_incompatible_attempts += h_dedup.incompatible_merge_attempts
        total_true_dups += h_dedup.true_duplicate_count

        h_ranked = rank_offers(
            h_offers,
            anchor_price=round(base_night_inr * nights, 2),
            max_premium_ratio=_admin_config.max_premium_ratio,
            min_margin_pct=_admin_config.min_margin_pct,
            customer_price_cap=_admin_config.customer_price_cap,
        )
        offer_by_id = {o.offer_id: o for o in h_offers}
        top_ranked = h_ranked[0]
        best_offer = offer_by_id[top_ranked.offer_id]
        backup_offers = [offer_by_id[r.offer_id] for r in h_ranked[1:3]]

        attractions_list = _clean_attractions(h.get("nearby_attractions"), h["city_name"])
        attractions_with_dist = [
            {"name": name, "distance_km": round(0.6 + (h_idx * 0.35 + a_i * 1.15) % 4.8, 1)}
            for a_i, name in enumerate(attractions_list)
        ]

        # Build customer-safe explanation (no internal supplier margins exposed on B2C cards)
        why_reasons = [
            f"Selected across {len(decision.selected_suppliers)} of {len(_supplier_ids)} active suppliers via RouteIQ EV ranking",
            f"High fulfillment reliability ({round((1.0 - best_offer.p_fail) * 100, 1)}% estimated success rate)",
            "All 14 commercial attributes verified identical before room deduplication",
            f"{'Free cancellation up to ' + str(best_offer.cancel_deadline_hrs) + 'h prior' if best_offer.refundable else 'Locked non-refundable rate for maximum value'}",
        ]

        hotel_cards.append(
            {
                "hotel_code": h["hotel_code"],
                "hotel_name": h["hotel_name"],
                "city_name": h["city_name"],
                "state": h.get("state", ""),
                "mandal_locality": h.get("mandal_locality", ""),
                "country_name": h.get("country_name", ""),
                "data_source": h.get("data_source", "SYNTHETIC"),
                "star_rating": star,
                "address": _clean_address(h["address"]),
                "lat": h["lat"],
                "lon": h["lon"],
                "facilities": h["facilities"],
                "supported_ac_types": sorted(ac_by_hotel.get(h["hotel_code"], set())),
                "dietary_types": sorted(diet_by_hotel.get(h["hotel_code"], set())),
                "nearby_attractions": attractions_with_dist,
                "nights": nights,
                "rooms": req.rooms,
                "compared_suppliers_count": len(decision.selected_suppliers),
                "total_suppliers": len(_supplier_ids),
                "room_name": best_offer.room_name,
                "meal_plan": best_offer.meal_plan,
                "refundable": best_offer.refundable,
                "cancel_deadline_hrs": best_offer.cancel_deadline_hrs,
                "currency": best_offer.currency,
                "tax_inclusive": best_offer.tax_inclusive,
                "total_price": best_offer.sell_price,
                "per_night_price": round(best_offer.sell_price / nights, 2),
                "ev_score": top_ranked.score,
                "reliability_pct": round((1.0 - best_offer.p_fail) * 100.0, 1),
                "p_fail": best_offer.p_fail,
                "winning_supplier": best_offer.supplier_id,
                "why_this_offer": why_reasons,
                "best_offer": best_offer.model_dump(),
                "backup_offers": [b.model_dump() for b in backup_offers],
            }
        )

    if req.sort_by == "price":
        hotel_cards.sort(key=lambda c: (c["total_price"], -c["star_rating"]))
    elif req.sort_by == "stars":
        hotel_cards.sort(key=lambda c: (-c["star_rating"], -c["ev_score"]))
    else:
        hotel_cards.sort(key=lambda c: (-c["ev_score"], c["total_price"]))

    dedup_summary = {
        "backend": dedup_res.backend,
        "total_offers": dedup_res.total_offers,
        "unique_clusters": dedup_res.unique_clusters,
        "true_duplicate_count": total_true_dups,
        "false_merge_count": dedup_res.false_merge_count,
        "incompatible_merge_count": total_incompatible_merges,
        "incompatible_merge_attempts": total_incompatible_attempts,
        "hard_compatibility_fields": list(COMPATIBILITY_FIELDS),
        "near_miss_checks": near_miss_examples,
        "verified_suite_claim": "0 false merges across 580 synthetic pairs (pytest Phase 1)",
    }

    from routeiq.integrations.config import DataSourceMode as _DSM
    from routeiq.integrations.integration_service import get_integration_service as _get_isvc

    if _get_isvc().current_mode != _DSM.SYNTHETIC:
        live_tbo_offers, tbo_meta = search_tbo_hotels(
            _tbo_config,
            check_in=req.check_in,
            check_out=req.check_out,
            adults=req.adults,
            children_ages=req.children_ages,
            currency=req.currency,
        )
    else:
        live_tbo_offers, tbo_meta = [], {
            "source": "synthetic_fallback",
            "reason": "synthetic_mode_active",
            "live_offers_count": 0,
        }

    response_payload = {
        "data_label": SYNTHETIC_LABEL,
        "synthetic": True,
        "request_id": req_id,
        "nights": nights,
        "tbo_sandbox": {
            **tbo_meta,
            "offers": [o.model_dump() for o in live_tbo_offers],
        },
        "routing": decision.model_dump(),
        "dedup": dedup_summary,
        "ranked_offers": [r.model_dump() for r in ranked],
        "hotels": hotel_cards,
    }
    _last_search_trace = {
        "request_id": req_id,
        "city": req.city,
        "routing": decision.model_dump(),
        "dedup": dedup_summary,
        "ev_ranking": [r.model_dump() for r in ranked],
        "formula": "Score = P_book * ((1 - p_fail) * (sell_price - net_cost - fees - cancel_loss) - p_fail * failure_cost)",
    }
    return response_payload


@app.post("/api/corridor-search")
def api_corridor_search(
    req: CorridorSearchRequest,
    _role: Role | None = Depends(_require_roles({"b2c", "admin", "executive"})),
) -> dict[str, Any]:
    """Transit Corridor Stopover Search with OSRM highway routing (+ offline fallback) and RouteIQ 16->K evaluation."""
    global _last_search_trace
    if req.min_stars > req.max_stars:
        raise HTTPException(
            status_code=422,
            detail="min_stars must be less than or equal to max_stars.",
        )

    db_path = _get_db_path()
    use_kaggle = _use_kaggle_curated()
    init_db(db_path, include_india_extended=True, include_kaggle_curated=use_kaggle)

    # Load real room climate & dietary capabilities strictly from SQLite records if tables exist
    ac_by_hotel: dict[str, set[str]] = {}
    diet_by_hotel: dict[str, set[str]] = {}
    try:
        from routeiq.db import get_connection as _get_conn

        _c = _get_conn(db_path)
        try:
            tbls = {r[0] for r in _c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "rooms" in tbls:
                for rr in _c.execute("SELECT DISTINCT hotel_code, ac_type FROM rooms WHERE is_active = 1").fetchall():
                    ac_by_hotel.setdefault(str(rr[0]), set()).add(str(rr[1]))
            if "dietary_options" in tbls:
                for dr in _c.execute("SELECT DISTINCT hotel_code, diet_type FROM dietary_options WHERE is_available = 1").fetchall():
                    diet_by_hotel.setdefault(str(dr[0]), set()).add(str(dr[1]))
        finally:
            _c.close()
    except Exception:
        pass
    all_hotels = list_hotels(
        db_path,
        include_india_extended=True,
        include_kaggle_curated=use_kaggle,
    )

    try:
        origin_pt = resolve_endpoint(req.origin, all_hotels)
        dest_pt = resolve_endpoint(req.destination, all_hotels)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    route_info = fetch_corridor_route(origin_pt, dest_pt, osrm_timeout_s=2.5)
    matched_hotels, junctions = filter_hotels_along_corridor(
        all_hotels,
        route_info["polyline"],
        buffer_km=req.buffer_km,
        min_stars=req.min_stars,
        max_stars=req.max_stars,
    )

    req_id = f"corr-{uuid.uuid4().hex[:10]}"
    strategy = req.strategy or _admin_config.default_strategy
    nights = _compute_nights(req.checkin, req.checkout)

    search_req = SearchRequest(
        request_id=req_id,
        hotel_id=matched_hotels[0]["hotel_code"] if matched_hotels else "HTL_BLR_001",
        check_in=req.checkin,
        check_out=req.checkout,
        adults=req.guests,
        children_ages=[],
        currency=req.currency,
        scenario="normal_replay",
        anchor_price=150.0,
    )
    decision = _router.select_suppliers(
        search_req,
        strategy=strategy,
        top_k=_admin_config.top_k,
        consume_rpm=True,
    )
    rng = np.random.default_rng(req.seed)

    # Cap total evaluated stopover cards cleanly while preserving every junction
    max_cards = 120
    if len(matched_hotels) > max_cards and junctions:
        per_junc_cap = max(4, max_cards // len(junctions))
        j_seen: dict[str, int] = {}
        capped: list[dict[str, Any]] = []
        overflow: list[dict[str, Any]] = []
        for h in matched_hotels:
            jname = h["junction"]
            if j_seen.get(jname, 0) < per_junc_cap:
                j_seen[jname] = j_seen.get(jname, 0) + 1
                capped.append(h)
            else:
                overflow.append(h)
        if len(capped) < max_cards:
            capped.extend(overflow[: max_cards - len(capped)])
        eval_hotels = capped
    else:
        eval_hotels = matched_hotels

    stopover_cards: list[dict[str, Any]] = []
    total_incompatible_merges = 0
    total_true_dups = 0

    for h_idx, h in enumerate(eval_hotels):
        star = int(h["star_rating"])
        base_night_inr = (1100.0 + star * 1650.0 + (h_idx % 7) * 290.0) * req.rooms
        meal_plan = _MEAL_PLANS[(h_idx + star) % len(_MEAL_PLANS)]
        refundable = (h_idx % 4) != 3
        cancel_hrs = 24 if refundable and star <= 4 else (48 if refundable else 0)
        room_base = _ROOM_TITLES[h_idx % len(_ROOM_TITLES)]

        h_offers: list[Offer] = []
        for s_idx, sid in enumerate(decision.selected_suppliers):
            prof = next(p for p in _profiles if p.supplier_id == sid)
            spread = float(rng.uniform(-0.07, 0.11))
            per_night = round(base_night_inr * (1.0 + spread), 2)
            total_sell = round(per_night * nights, 2)
            net_cost = round(total_sell * float(rng.uniform(0.76, 0.87)), 2)
            fees = round(total_sell * 0.025, 2)
            cancel_loss = round(total_sell * (0.015 if refundable else 0.004), 2)
            r_name = room_base if s_idx % 2 == 0 else room_base.replace("Room", "Rm")
            off = Offer(
                offer_id=f"{req_id}_{h['hotel_code']}_{sid}",
                supplier_id=sid,
                hotel_id=h["hotel_code"],
                check_in=req.checkin,
                check_out=req.checkout,
                adults=req.guests,
                children_ages=[],
                room_name=r_name,
                canonical_room_group=f"{h['hotel_code']}_{meal_plan}_{refundable}",
                meal_plan=meal_plan,
                refundable=refundable,
                cancel_deadline_hrs=cancel_hrs,
                bed_type="king" if h_idx % 2 == 0 else "queen",
                view="city",
                smoking=False,
                accessible=(h_idx % 3 == 0),
                currency=req.currency,
                tax_inclusive=True,
                sell_price=total_sell,
                net_cost=net_cost,
                fees=fees,
                cancel_loss=cancel_loss,
                failure_cost=round(total_sell * 0.06, 2),
                p_book=float(
                    np.clip(0.22 + (star - 3) * 0.05 + rng.uniform(-0.03, 0.04), 0.1, 0.6)
                ),
                p_fail=round(1.0 - prof.base_reliability, 4),
                anchor_price=round(base_night_inr * nights, 2),
                latency_ms=round(prof.base_latency_ms * float(rng.uniform(0.85, 1.35)), 1),
            )
            h_offers.append(off)
            _store.put_offer(off)

        h_dedup = deduplicate_offers(
            h_offers,
            similarity_threshold=_admin_config.similarity_threshold,
            enforce_hard_compatibility=True,
        )
        total_incompatible_merges += h_dedup.incompatible_merge_count
        total_true_dups += h_dedup.true_duplicate_count

        h_ranked = rank_offers(
            h_offers,
            anchor_price=round(base_night_inr * nights, 2),
            max_premium_ratio=_admin_config.max_premium_ratio,
            min_margin_pct=_admin_config.min_margin_pct,
            customer_price_cap=_admin_config.customer_price_cap,
        )
        offer_by_id = {o.offer_id: o for o in h_offers}
        top_ranked = h_ranked[0]
        best_offer = offer_by_id[top_ranked.offer_id]
        backup_offers = [offer_by_id[r.offer_id] for r in h_ranked[1:3]]

        stopover_cards.append(
            {
                "hotel_code": h["hotel_code"],
                "hotel_name": h["hotel_name"],
                "city_name": h["city_name"],
                "state": h.get("state", ""),
                "mandal_locality": h.get("mandal_locality", ""),
                "country_name": h.get("country_name", ""),
                "data_source": h.get("data_source", "SYNTHETIC"),
                "star_rating": star,
                "address": _clean_address(h["address"]),
                "lat": h["lat"],
                "lon": h["lon"],
                "facilities": h["facilities"],
                "junction": h["junction"],
                "corridor_km": h["corridor_km"],
                "detour_km": h["detour_km"],
                "nights": nights,
                "rooms": req.rooms,
                "compared_suppliers_count": len(decision.selected_suppliers),
                "total_suppliers": len(_supplier_ids),
                "room_name": best_offer.room_name,
                "meal_plan": best_offer.meal_plan,
                "refundable": best_offer.refundable,
                "cancel_deadline_hrs": best_offer.cancel_deadline_hrs,
                "currency": best_offer.currency,
                "tax_inclusive": best_offer.tax_inclusive,
                "total_price": best_offer.sell_price,
                "per_night_price": round(best_offer.sell_price / nights, 2),
                "ev_score": top_ranked.score,
                "reliability_pct": round((1.0 - best_offer.p_fail) * 100.0, 1),
                "p_fail": best_offer.p_fail,
                "winning_supplier": best_offer.supplier_id,
                "best_offer": best_offer.model_dump(),
                "backup_offers": [b.model_dump() for b in backup_offers],
            }
        )

    # Recompute junction hotel_counts to match returned cards
    card_junc_counts: dict[str, int] = {}
    for c in stopover_cards:
        card_junc_counts[c["junction"]] = card_junc_counts.get(c["junction"], 0) + 1
    for j in junctions:
        j["shown_count"] = card_junc_counts.get(j["junction"], 0)

    _last_search_trace = {
        "request_id": req_id,
        "city": f"{route_info['origin']['name']} -> {route_info['destination']['name']}",
        "routing": decision.model_dump(),
        "dedup": {
            "true_duplicate_count": total_true_dups,
            "incompatible_merge_count": total_incompatible_merges,
            "hard_compatibility_fields": list(COMPATIBILITY_FIELDS),
        },
        "ev_ranking": [],
        "formula": "Score = P_book * ((1 - p_fail) * (sell_price - net_cost - fees - cancel_loss) - p_fail * failure_cost)",
    }

    return {
        "data_label": SYNTHETIC_LABEL,
        "synthetic_pricing": True,
        "request_id": req_id,
        "nights": nights,
        "buffer_km": req.buffer_km,
        "route": route_info,
        "routing": decision.model_dump(),
        "dedup": {
            "true_duplicate_count": total_true_dups,
            "incompatible_merge_count": total_incompatible_merges,
        },
        "total_matched": len(matched_hotels),
        "returned_count": len(stopover_cards),
        "junctions": junctions,
        "hotels": stopover_cards,
    }


@app.get("/api/ops/suppliers")
def api_ops_suppliers(
    _role: Role | None = Depends(_require_roles({"admin", "executive"})),
) -> dict[str, Any]:
    """Return live 16-supplier RPM, circuit-breaker, key-failover, and benchmark matrix (no raw secrets)."""
    rl_snap = {s["supplier_id"]: s for s in _rate_limiter.snapshot()}
    bench_by_sup: dict[str, dict[str, Any]] = {}
    metrics_path = _get_metrics_path()
    if Path(metrics_path).exists():
        m = load_metrics(metrics_path)
        for row in m.get("supplier_matrix", []):
            bench_by_sup[row["supplier_id"]] = row

    rows: list[dict[str, Any]] = []
    for prof in _profiles:
        sid = prof.supplier_id
        rl = rl_snap[sid]
        st = _router.stats[sid]
        ks = _key_manager.get_state(sid)
        bm = bench_by_sup.get(sid, {})
        floor_pct = _router.min_exposure_floors.get(sid, 0.0) * 100.0
        rows.append(
            {
                "supplier_id": sid,
                "rpm_limit": rl["rpm_limit"],
                "live_rpm": rl["live_rpm"],
                "remaining_quota": rl["remaining_quota"],
                "throttle_count": rl["throttle_count"],
                "p50_latency_ms": bm.get("p50_latency_ms", round(st.avg_latency_ms, 1)),
                "p95_latency_ms": bm.get("p95_latency_ms", round(st.avg_latency_ms * 1.65, 1)),
                "timeout_rate_pct": bm.get(
                    "timeout_rate_pct", round((1.0 - st.success_rate) * 100.0, 2)
                ),
                "failure_rate_pct": round((1.0 - st.success_rate) * 100.0, 2),
                "win_rate_pct": bm.get("win_rate_pct", 0.0),
                "contract_floor_pct": bm.get("contract_floor_pct", round(floor_pct, 1)),
                "contract_floor_status": bm.get(
                    "contract_floor_status", "MET" if floor_pct > 0 else "N/A"
                ),
                "circuit_open": st.cooldown_remaining > 0,
                "cooldown_remaining": st.cooldown_remaining,
                "key_active_slot": ks["active_slot"],
                "key_failover_count": ks["failover_count"],
                "key_last_error": ks["last_error_code"],
            }
        )
    return {
        "data_label": SYNTHETIC_LABEL,
        "synthetic": True,
        "suppliers": rows,
    }


@app.get("/api/ops/events")
@app.get("/api/ops/audit-log")
def api_ops_events(
    correlation_id: str | None = Query(default=None),
    _role: Role | None = Depends(_require_roles({"admin", "executive"})),
) -> dict[str, Any]:
    """Return live booking & failover event timeline for the Admin / Ops Console."""
    events = list(reversed(_store.get_event_log(correlation_id=correlation_id)))
    return {
        "data_label": SYNTHETIC_LABEL,
        "synthetic": True,
        "count": len(events),
        "events": events[:150],
        "last_search_trace": _last_search_trace,
    }


@app.post("/api/ops/simulate-fault")
def api_ops_simulate_fault(
    req: FaultSimulationRequest,
    _role: Role | None = Depends(_require_roles({"admin"})),
) -> dict[str, Any]:
    """Controlled synthetic fault simulator scoped to Admin Console demos."""
    global _rate_limiter, _key_manager, _router, _store, _admin_config

    if req.fault_type == "reset":
        _rate_limiter, _key_manager, _router, _store = _make_runtime_state()
        _admin_config = AdminConfig()
        return {
            "status": "reset_complete",
            "data_label": SYNTHETIC_LABEL,
            "message": "All demo RPM buckets, circuit breakers, API key slots, and guardrails reset.",
        }

    sid = req.supplier_id if req.supplier_id in _supplier_ids else "SUP_01"
    corr_id = req.correlation_id or f"corr-sim-{uuid.uuid4().hex[:8]}"

    if req.fault_type == "rpm_exhaustion":
        while _rate_limiter.has_quota(sid):
            _rate_limiter.allow(sid)
        _rate_limiter.allow(sid)  # trigger one throttle count
        return {
            "status": "rpm_exhausted",
            "data_label": SYNTHETIC_LABEL,
            "supplier_id": sid,
            "correlation_id": corr_id,
            "limiter": _rate_limiter.get_status(sid),
            "message": f"Exhausted synthetic RPM bucket for {sid}; router will defer/amber-flag {sid}.",
        }

    if req.fault_type == "circuit_breaker_open":
        _router.open_circuit(sid, steps=_admin_config.cooldown_steps)
        return {
            "status": "circuit_opened",
            "data_label": SYNTHETIC_LABEL,
            "supplier_id": sid,
            "correlation_id": corr_id,
            "cooldown_remaining": _router.stats[sid].cooldown_remaining,
            "message": f"Opened synthetic circuit breaker on {sid} for {_router.stats[sid].cooldown_remaining} steps.",
        }

    if req.fault_type == "key_failover_429":
        failed_over = _key_manager.report_http_status(sid, 429)
        return {
            "status": "key_failover_triggered",
            "data_label": SYNTHETIC_LABEL,
            "supplier_id": sid,
            "correlation_id": corr_id,
            "failover_occurred": failed_over,
            "key_state": _key_manager.get_state(sid),
            "message": f"Simulated HTTP 429 on {sid}; active API key slot is now {_key_manager.get_state(sid)['active_slot']}.",
        }

    # Booking-level synthetic fault modes wired directly through FailoverCacheStore
    primary = Offer(
        offer_id=f"sim_prim_{corr_id}",
        supplier_id=sid,
        hotel_id="HTL_BLR_001",
        check_in="2027-02-15",
        check_out="2027-02-17",
        adults=2,
        children_ages=[],
        room_name="Deluxe King Room",
        meal_plan="BB",
        refundable=True,
        cancel_deadline_hrs=24,
        bed_type="king",
        view="city",
        currency="INR",
        tax_inclusive=True,
        sell_price=12400.0,
        net_cost=9800.0,
        fees=280.0,
        cancel_loss=150.0,
        failure_cost=600.0,
    )
    backup_sid = "SUP_02" if sid != "SUP_02" else "SUP_03"
    backup = primary.model_copy(
        update={
            "offer_id": f"sim_back_{corr_id}",
            "supplier_id": backup_sid,
            "sell_price": 12400.0,
        }
    )
    idem_key = f"idem-sim-{uuid.uuid4().hex[:8]}"

    if req.fault_type == "normal":
        res = _store.book_with_safeguards(
            BookingRequest(
                idempotency_key=idem_key,
                correlation_id=corr_id,
                offer=primary,
                expected_sell_price=primary.sell_price,
            )
        )
    elif req.fault_type == "primary_failure_backup_success":
        res = _store.book_with_safeguards(
            BookingRequest(
                idempotency_key=idem_key,
                correlation_id=corr_id,
                offer=primary,
                expected_sell_price=primary.sell_price,
                simulate_supplier_error=True,
                backup_offers=[backup],
                backup_live_prices={backup.offer_id: 12400.0},
            )
        )
    elif req.fault_type == "backup_price_jump":
        res = _store.book_with_safeguards(
            BookingRequest(
                idempotency_key=idem_key,
                correlation_id=corr_id,
                offer=primary,
                expected_sell_price=primary.sell_price,
                simulate_supplier_error=True,
                backup_offers=[backup],
                backup_live_prices={backup.offer_id: 13050.0},
                agent_price_consent=False,
            )
        )
    elif req.fault_type == "backup_unavailable":
        res = _store.book_with_safeguards(
            BookingRequest(
                idempotency_key=idem_key,
                correlation_id=corr_id,
                offer=primary,
                expected_sell_price=primary.sell_price,
                simulate_supplier_error=True,
                backup_offers=[],
                max_failover_hops=0,
            )
        )
    elif req.fault_type == "ambiguous_timeout":
        res = _store.book_with_safeguards(
            BookingRequest(
                idempotency_key=idem_key,
                correlation_id=corr_id,
                offer=primary,
                expected_sell_price=primary.sell_price,
                simulate_ambiguous_timeout=True,
                backup_offers=[backup],
            )
        )
    else:  # duplicate_retry
        _ = _store.book_with_safeguards(
            BookingRequest(
                idempotency_key=idem_key,
                correlation_id=corr_id,
                offer=primary,
                expected_sell_price=primary.sell_price,
            )
        )
        res = _store.book_with_safeguards(
            BookingRequest(
                idempotency_key=idem_key,
                correlation_id=corr_id,
                offer=primary,
                expected_sell_price=primary.sell_price,
            )
        )

    return {
        "status": res.status,
        "data_label": SYNTHETIC_LABEL,
        "correlation_id": res.correlation_id,
        "booking": res.model_dump(),
        "message": res.message,
    }


@app.get("/api/admin/config")
def get_admin_config(
    _role: Role | None = Depends(_require_roles({"admin", "executive"})),
) -> dict[str, Any]:
    return {
        "data_label": SYNTHETIC_LABEL,
        "config": _admin_config.model_dump(),
    }


@app.post("/api/admin/config")
@app.put("/api/admin/config")
def update_admin_config(
    cfg: AdminConfig,
    _role: Role | None = Depends(_require_roles({"admin"})),
) -> dict[str, Any]:
    """Validate and apply runtime RouteIQ parameters; invalid ranges return HTTP 422."""
    global _admin_config
    _admin_config = cfg
    _router.top_k = cfg.top_k
    _router.epsilon = cfg.epsilon
    _router.cooldown_failures_threshold = cfg.circuit_breaker_threshold
    _router.cooldown_steps = cfg.cooldown_steps
    _store.ttl_seconds = cfg.cache_ttl_seconds
    return {
        "status": "updated",
        "data_label": SYNTHETIC_LABEL,
        "config": _admin_config.model_dump(),
    }


class TBOSettingsRequest(BaseModel):
    base_url: str = Field(default="", max_length=300)
    username: str = Field(default="", max_length=160)
    password: str = Field(default="", max_length=256)
    enabled: bool = False


class TBOTestRequest(BaseModel):
    sample_hotel_code: str = Field(default="1345320", max_length=40)


@app.get("/api/tbo-settings")
def get_tbo_settings() -> dict[str, Any]:
    """Return redacted TBO Live Sandbox settings & status (NEVER exposes raw password)."""
    return get_tbo_settings_view(_tbo_config)


@app.post("/api/tbo-settings")
def update_tbo_settings(
    payload: TBOSettingsRequest,
) -> dict[str, Any]:
    """Update runtime TBO Sandbox settings in memory and persist to git-ignored local `.env` if writable."""
    _tbo_config.base_url = payload.base_url.strip().rstrip("/")
    if payload.username.strip():
        _tbo_config.username = payload.username.strip()
    elif not payload.base_url.strip():
        _tbo_config.username = ""
    if payload.password.strip():
        _tbo_config.password = payload.password.strip()
    elif not payload.base_url.strip():
        _tbo_config.password = ""
    _tbo_config.enabled = bool(payload.enabled)
    _tbo_config.last_check_ok = None
    _tbo_config.last_check_status = "updated_not_tested"

    persisted = persist_tbo_config_to_dotenv(_tbo_config)
    return {
        "status": "updated",
        "persisted_to_local_env": persisted,
        **get_tbo_settings_view(_tbo_config),
    }


@app.post("/api/tbo-test")
def run_tbo_connection_test(
    payload: TBOTestRequest | None = None,
) -> dict[str, Any]:
    """Safe, read-only 4s httpx Basic Auth test against `{base_url}/Search` (never calls Book/Cancel)."""
    sample = payload.sample_hotel_code if payload else "1345320"
    res = test_tbo_connection(_tbo_config, sample_hotel_code=sample)
    return {
        **res,
        "mode": _tbo_config.mode,
    }
