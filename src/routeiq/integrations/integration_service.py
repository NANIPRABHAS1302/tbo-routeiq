"""External Provider Integration Orchestrator & 3-Mode Source Controller (Phase 3.7).

Supports three explicit, non-deceptive inventory modes:
- `SYNTHETIC`:         Existing 16-supplier synthetic simulator (`SIMULATED SUPPLIER INVENTORY`).
- `TBO_API`:           Authorized TBO Hotel API inventory ONLY (`TBO SANDBOX INVENTORY` /
                       `TBO API INVENTORY`). NEVER silently substitutes simulated inventory.
- `HYBRID_EVALUATION`: Clearly separated side-by-side comparison of authorized TBO API
                       inventory and synthetic supplier experiments (`HYBRID EVALUATION`).

Routes normalized TBO offers through RouteIQ's existing `listing_ranker.py` without
fabricating 16 live suppliers from a single aggregated TBO response.
"""

from __future__ import annotations

from typing import Any

from routeiq.integrations.base_provider import ProviderCheckResult, ProviderStatus
from routeiq.integrations.config import DataSourceMode, IntegrationsConfig, load_integrations_config
from routeiq.integrations.tbo_air import TBOAirAuthAdapter
from routeiq.integrations.tbo_hotel import TBOHotelProvider
from routeiq.listing_ranker import ListingCandidate, rank_customer_listings


class IntegrationService:
    def __init__(self, config: IntegrationsConfig | None = None) -> None:
        self.config = config or load_integrations_config()
        self.current_mode: DataSourceMode = self.config.default_mode
        self.hotel_provider = TBOHotelProvider(self.config)
        self.air_adapter = TBOAirAuthAdapter(self.config)

    def reload_config(self) -> dict[str, Any]:
        self.config = load_integrations_config()
        self.hotel_provider.config = self.config
        self.air_adapter.config = self.config
        return self.config.sanitized_report()

    def set_mode(self, mode: DataSourceMode) -> DataSourceMode:
        self.current_mode = mode
        return self.current_mode

    def status_dashboard(self) -> dict[str, Any]:
        """Sanitized Admin & Executive integration status snapshot (zero secrets/tokens)."""
        hotel_snap = self.hotel_provider.health.snapshot(
            environment=self.config.hotel.environment,
            configured=self.config.hotel.configured,
            enabled=self.config.hotel.enabled,
            current_mode=self.current_mode.value,
            search_capable=True,
            details_capable=True,
            prebook_capable=False,  # Kept disabled until explicitly confirmed non-transactional
            booking_enabled=False,  # Hard-disabled in Phase 3.7
        )
        air_snap = self.air_adapter.health.snapshot(
            environment="sandbox" if self.config.air.host_matches_docs else "unconfirmed",
            configured=self.config.air.configured,
            enabled=self.config.air.enabled,
            current_mode="ISOLATED_AUTH_ONLY",
            search_capable=False,
            details_capable=False,
            prebook_capable=False,
            booking_enabled=False,
        )
        return {
            "current_mode": self.current_mode.value,
            "available_modes": [m.value for m in DataSourceMode],
            "config_report": self.config.sanitized_report(),
            "hotel_provider": hotel_snap,
            "air_provider": air_snap,
        }

    async def test_hotel_connection(self) -> ProviderCheckResult:
        return await self.hotel_provider.check_connectivity()

    async def test_air_auth(self) -> ProviderCheckResult:
        return await self.air_adapter.validate_agency()

    async def fetch_tbo_hotel_cards(
        self,
        *,
        destination: str,
        check_in: str,
        check_out: str,
        adults: int = 2,
        children_ages: list[int] | None = None,
        rooms_count: int = 1,
        sort_by: str = "recommended",
    ) -> dict[str, Any]:
        """Fetch, normalize, group by property, and rank official TBO Hotel API inventory."""
        records, check_res = await self.hotel_provider.search_hotels(
            destination=destination,
            check_in=check_in,
            check_out=check_out,
            adults=adults,
            children_ages=children_ages,
            rooms_count=rooms_count,
        )

        if not check_res.app_success:
            return {
                "available": False,
                "inventory_label": self.config.hotel.inventory_label,
                "status": check_res.status.value,
                "latency_ms": check_res.latency_ms,
                "message": check_res.message,
                "unsupported_filters_note": "AC/Non-AC and dietary kitchen filters are not exposed by the TBO Hotel Search API.",
                "hotel_count": 0,
                "room_offer_count": 0,
                "hotels": [],
            }

        # Group normalized room offers by provider_hotel_code (preserving original currency!)
        by_hotel: dict[str, list[dict[str, Any]]] = {}
        for rec in records:
            by_hotel.setdefault(rec["provider_hotel_code"], []).append(rec)

        candidates: list[ListingCandidate] = []
        for hcode, offers in by_hotel.items():
            offers.sort(key=lambda x: x["total_payable"])
            best = offers[0]
            comp_fields = sum(
                1
                for val in (
                    best.get("hotel_name"),
                    best.get("address"),
                    best.get("latitude"),
                    best.get("star_rating"),
                    best.get("description"),
                    best.get("amenities"),
                    best.get("images"),
                    best.get("meal_plan"),
                    best.get("refundability") is not None,
                )
                if val
            )
            completeness = round(comp_fields / 9.0, 2)
            candidates.append(
                ListingCandidate(
                    product_id=best["canonical_hotel_id"],
                    title=best["hotel_name"],
                    product_type="hotel",
                    total_price_minor=int(round(best["total_payable"] * 100)),
                    available=True,
                    search_relevance=0.90,
                    supplier_reliability=0.92,
                    content_completeness=completeness,
                    verified_guest_rating=None,  # Official TBO Search has no local guest reviews -> renormalized cleanly
                    refundable=bool(best["refundability"]) if best["refundability"] is not None else False,
                    cancel_deadline_hrs=int(best["cancel_deadline_hrs"] or 0),
                    payment_terms=str(best["payment_terms"] or "unknown"),
                    metadata={
                        "provider_hotel_code": hcode,
                        "canonical_hotel_id": best["canonical_hotel_id"],
                        "hotel_name": best["hotel_name"],
                        "city": best["city"] or destination,
                        "country": best["country"],
                        "address": best["address"],
                        "star_rating": best["star_rating"],
                        "latitude": best["latitude"],
                        "longitude": best["longitude"],
                        "description": best["description"],
                        "amenities": best["amenities"][:12],
                        "images": best["images"][:6],
                        "best_room_category": best["room_category"],
                        "best_meal_plan": best["meal_plan"],
                        "best_refundability": best["refundability"],
                        "best_cancellation_deadline": best["cancellation_deadline"],
                        "best_payment_terms": best["payment_terms"],
                        "base_price": best["base_price"],
                        "tax_amount": best["tax_amount"],
                        "total_payable": best["total_payable"],
                        "currency": best["currency"],
                        "room_offer_count": len(offers),
                        "inventory_source": best["inventory_source"],
                        "provider_name": "TBO_HOTEL_API",
                        "booking_enabled": False,
                        "offers": offers[:8],
                    },
                )
            )

        sort_map = {
            "ev": "recommended",
            "recommended": "recommended",
            "price": "price_asc",
            "price_asc": "price_asc",
            "price_desc": "price_desc",
            "stars": "recommended",
            "rating": "rating",
            "cancellation_flexibility": "cancellation_flexibility",
        }
        ranked = rank_customer_listings(candidates, sort_by=sort_map.get(sort_by, "recommended"))
        return {
            "available": True,
            "inventory_label": self.config.hotel.inventory_label,
            "status": check_res.status.value,
            "latency_ms": check_res.latency_ms,
            "message": check_res.message,
            "unsupported_filters_note": "AC/Non-AC and dietary kitchen filters are not exposed by the TBO Hotel Search API.",
            "hotel_count": len(by_hotel),
            "room_offer_count": len(records),
            "hotels": ranked["ranked"],
        }


_SINGLETON_SERVICE: IntegrationService | None = None


def get_integration_service() -> IntegrationService:
    global _SINGLETON_SERVICE
    if _SINGLETON_SERVICE is None:
        _SINGLETON_SERVICE = IntegrationService()
    return _SINGLETON_SERVICE
