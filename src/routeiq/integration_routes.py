"""FastAPI Routes for Official TBO Provider Integration & 3-Mode Inventory Control (Phase 3.7).

Security & Authorization:
- Admin/Executive endpoints (`/api/integrations/status`, `/api/integrations/mode`,
  `/api/integrations/test-hotel`, `/api/integrations/test-air`, `/api/integrations/executive-summary`)
  enforce strict session RBAC (HTTP 401/403 on unauthorized callers).
- NEVER exposes usernames, passwords, API keys, tokens, Authorization headers, or raw private payloads.
- Real booking/cancellation/transactional PreBook endpoint is hard-blocked with HTTP 403.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from routeiq.auth_routes import require_session_user
from routeiq.integrations.config import DataSourceMode
from routeiq.integrations.integration_service import get_integration_service

router = APIRouter(prefix="/api/integrations", tags=["external-integrations"])


def _require_admin_or_exec(user: dict[str, Any] = Depends(require_session_user)) -> dict[str, Any]:
    roles = set(user.get("roles") or [])
    if not (roles & {"admin", "executive"}):
        raise HTTPException(status_code=403, detail="Administrator or Executive role required.")
    return user


def _require_admin_only(user: dict[str, Any] = Depends(require_session_user)) -> dict[str, Any]:
    roles = set(user.get("roles") or [])
    if "admin" not in roles:
        raise HTTPException(status_code=403, detail="Administrator role required.")
    return user


class ModeUpdateRequest(BaseModel):
    mode: Literal["SYNTHETIC", "TBO_API", "HYBRID_EVALUATION"]


class TBOHotelSearchRequest(BaseModel):
    destination: str = Field(default="Bengaluru", min_length=2, max_length=80)
    check_in: str = Field(default="2027-02-15", pattern=r"^\d{4}-\d{2}-\d{2}$")
    check_out: str = Field(default="2027-02-17", pattern=r"^\d{4}-\d{2}-\d{2}$")
    adults: int = Field(default=2, ge=1, le=12)
    children_ages: list[int] = Field(default_factory=list)
    rooms_count: int = Field(default=1, ge=1, le=5)
    sort_by: str = Field(default="recommended")
    requested_mode: Literal["SYNTHETIC", "TBO_API", "HYBRID_EVALUATION"] | None = None


class TBOHotelDetailsRequest(BaseModel):
    hotel_codes: list[str] = Field(min_length=1, max_length=10)


@router.get("/status")
def get_integrations_status(
    _user: dict[str, Any] = Depends(_require_admin_or_exec),
) -> dict[str, Any]:
    """Sanitized Admin/Executive External Provider Integration status (zero credentials/tokens)."""
    svc = get_integration_service()
    return svc.status_dashboard()


@router.get("/mode")
def get_public_inventory_mode() -> dict[str, Any]:
    """Non-sensitive current data source mode & label for Hotel Search UI."""
    svc = get_integration_service()
    return {
        "current_mode": svc.current_mode.value,
        "available_modes": [m.value for m in DataSourceMode],
        "tbo_configured": svc.config.hotel.configured,
        "tbo_inventory_label": svc.config.hotel.inventory_label,
        "booking_enabled": False,
    }


@router.post("/mode")
def update_inventory_mode(
    payload: ModeUpdateRequest,
    _user: dict[str, Any] = Depends(_require_admin_only),
) -> dict[str, Any]:
    """Switch active platform inventory mode (SYNTHETIC | TBO_API | HYBRID_EVALUATION)."""
    svc = get_integration_service()
    new_mode = svc.set_mode(DataSourceMode(payload.mode))
    return {"status": "updated", "current_mode": new_mode.value}


@router.post("/test-hotel")
async def test_tbo_hotel_provider(
    _user: dict[str, Any] = Depends(_require_admin_only),
) -> dict[str, Any]:
    """Authorized minimal read-only TBO Hotel API connectivity & application-level auth check."""
    svc = get_integration_service()
    res = await svc.test_hotel_connection()
    return {
        "provider_name": res.provider_name,
        "environment": res.environment,
        "request_type": res.request_type,
        "status": res.status.value,
        "http_status": res.http_status,
        "app_status_code": res.app_status_code,
        "app_success": res.app_success,
        "record_count": res.record_count,
        "latency_ms": res.latency_ms,
        "correlation_id": res.correlation_id,
        "sanitized_error_category": res.sanitized_error_category,
        "message": res.message,
        "timestamp": res.timestamp,
    }


@router.post("/test-air")
async def test_tbo_air_provider(
    _user: dict[str, Any] = Depends(_require_admin_only),
) -> dict[str, Any]:
    """Isolated TBO Air ValidateAgency auth check (never exposes TokenId)."""
    svc = get_integration_service()
    res = await svc.test_air_auth()
    return {
        "provider_name": res.provider_name,
        "environment": res.environment,
        "request_type": res.request_type,
        "status": res.status.value,
        "http_status": res.http_status,
        "app_status_code": res.app_status_code,
        "app_success": res.app_success,
        "latency_ms": res.latency_ms,
        "correlation_id": res.correlation_id,
        "sanitized_error_category": res.sanitized_error_category,
        "message": res.message,
        "timestamp": res.timestamp,
    }


@router.post("/hotel-search")
async def tbo_hotel_live_search(payload: TBOHotelSearchRequest) -> dict[str, Any]:
    """Read-only official TBO Hotel API search returning normalized cards with explicit source labeling.

    Never silently substitutes simulated inventory when mode is `TBO_API`.
    """
    svc = get_integration_service()
    eff_mode = DataSourceMode(payload.requested_mode) if payload.requested_mode else svc.current_mode
    if eff_mode == DataSourceMode.SYNTHETIC:
        return {
            "mode": DataSourceMode.SYNTHETIC.value,
            "inventory_label": "SIMULATED SUPPLIER INVENTORY",
            "available": False,
            "message": "Platform is in SYNTHETIC mode. Switch to TBO_API or HYBRID_EVALUATION to query live TBO Hotel API.",
            "hotels": [],
        }
    out = await svc.fetch_tbo_hotel_cards(
        destination=payload.destination,
        check_in=payload.check_in,
        check_out=payload.check_out,
        adults=payload.adults,
        children_ages=payload.children_ages,
        rooms_count=payload.rooms_count,
        sort_by=payload.sort_by,
    )
    return {
        "mode": eff_mode.value,
        "booking_enabled": False,
        **out,
    }


@router.post("/hotel-details")
async def tbo_hotel_live_details(payload: TBOHotelDetailsRequest) -> dict[str, Any]:
    """Read-only official TBO `/Hoteldetails` lookup returning normalized property amenities & image references."""
    svc = get_integration_service()
    details, res = await svc.hotel_provider.get_hotel_details(payload.hotel_codes)
    sanitized = [
        {
            "provider_hotel_code": str(d.get("HotelCode") or ""),
            "hotel_name": str(d.get("HotelName") or ""),
            "address": d.get("Address"),
            "country": d.get("CountryName"),
            "pin_code": d.get("PinCode"),
            "description": d.get("Description"),
            "facilities": d.get("HotelFacilities") or [],
            "images": (d.get("Images") or [])[:8],
            "inventory_source": svc.config.hotel.inventory_label,
        }
        for d in details
        if isinstance(d, dict)
    ]
    return {
        "status": res.status.value,
        "app_success": res.app_success,
        "latency_ms": res.latency_ms,
        "count": len(sanitized),
        "hotels": sanitized,
    }


@router.post("/book")
async def disabled_live_booking() -> dict[str, Any]:
    """Hard safety block preventing real hotel/flight bookings, payments, or cancellations."""
    raise HTTPException(
        status_code=403,
        detail=(
            "Real TBO booking, cancellation, payment, and transactional PreBook execution are strictly "
            "disabled in Phase 3.7 read-only validation mode. Use the synthetic checkout simulator for demos."
        ),
    )


@router.get("/executive-summary")
def get_executive_tbo_validation(
    _user: dict[str, Any] = Depends(_require_admin_or_exec),
) -> dict[str, Any]:
    """Measured Official TBO API validation metrics ONLY (shows 'Not Yet Verified' when unrun)."""
    svc = get_integration_service()
    snap = svc.hotel_provider.health.snapshot(
        environment=svc.config.hotel.environment,
        configured=svc.config.hotel.configured,
        enabled=svc.config.hotel.enabled,
        current_mode=svc.current_mode.value,
        search_capable=True,
        details_capable=True,
        prebook_capable=False,
        booking_enabled=False,
    )
    verified = snap["successful_requests"] > 0
    return {
        "section_label": "B. Official TBO API Validation",
        "verified": verified,
        "display_state": "VERIFIED" if verified else "Not Yet Verified",
        "provider_name": snap["provider_name"],
        "environment": snap["environment"],
        "inventory_label": svc.config.hotel.inventory_label,
        "note": "Displays measured official TBO API validation results only. Never recomputes 16-supplier synthetic savings from a single aggregated TBO API response.",
        "metrics": {
            "successful_documented_requests": snap["successful_requests"] if verified else "Not Yet Verified",
            "returned_hotel_count": snap["returned_hotel_count"] if snap["returned_hotel_count"] is not None else "Not Yet Verified",
            "returned_room_offer_count": snap["returned_room_offer_count"] if snap["returned_room_offer_count"] is not None else "Not Yet Verified",
            "response_latency_ms": snap["measured_response_latency_ms"] if verified else "Not Yet Verified",
            "normalized_record_count": snap["normalized_record_count"] if snap["normalized_record_count"] is not None else "Not Yet Verified",
            "availability_field_coverage_pct": snap["coverage"]["availability_field_coverage_pct"] if snap["coverage"]["availability_field_coverage_pct"] is not None else "Not Yet Verified",
            "cancellation_policy_coverage_pct": snap["coverage"]["cancellation_policy_coverage_pct"] if snap["coverage"]["cancellation_policy_coverage_pct"] is not None else "Not Yet Verified",
            "payment_term_coverage_pct": snap["coverage"]["payment_term_coverage_pct"] if snap["coverage"]["payment_term_coverage_pct"] is not None else "Not Yet Verified",
            "image_and_amenity_coverage_pct": snap["coverage"]["image_and_amenity_coverage_pct"] if snap["coverage"]["image_and_amenity_coverage_pct"] is not None else "Not Yet Verified",
        },
    }
