"""Base Provider Contract & Standardized Connectivity Status Classifications (Phase 3.7)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ProviderStatus(str, Enum):
    NOT_CONFIGURED = "NOT_CONFIGURED"
    CONFIGURED_UNVERIFIED = "CONFIGURED_UNVERIFIED"
    AUTHENTICATION_SUCCESS = "AUTHENTICATION_SUCCESS"
    AUTHENTICATION_FAILED = "AUTHENTICATION_FAILED"
    NETWORK_UNAVAILABLE = "NETWORK_UNAVAILABLE"
    ACCESS_RESTRICTED = "ACCESS_RESTRICTED"
    RATE_LIMITED = "RATE_LIMITED"
    INVALID_REQUEST_SCHEMA = "INVALID_REQUEST_SCHEMA"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    CONNECTED = "CONNECTED"


@dataclass
class ProviderCheckResult:
    provider_name: str
    environment: str
    request_type: str
    status: ProviderStatus
    http_status: int | None
    app_status_code: int | str | None
    app_success: bool
    latency_ms: float | None
    record_count: int = 0
    correlation_id: str = ""
    sanitized_error_category: str | None = None
    message: str = ""
    timestamp: str = ""
    details: dict[str, Any] = field(default_factory=dict)


class BaseHotelProvider(ABC):
    provider_name: str = "base"

    @abstractmethod
    async def check_connectivity(self) -> ProviderCheckResult:
        """Execute a minimal read-only authorized connectivity & app-level auth check."""

    @abstractmethod
    async def lookup_city_code(self, destination: str, country_code: str = "IN") -> tuple[str | None, ProviderCheckResult]:
        """Resolve a destination city name to a provider city code."""

    @abstractmethod
    async def search_hotels(
        self,
        *,
        destination: str,
        check_in: str,
        check_out: str,
        adults: int = 2,
        children_ages: list[int] | None = None,
        rooms_count: int = 1,
        max_hotels: int = 25,
    ) -> tuple[list[dict[str, Any]], ProviderCheckResult]:
        """Run read-only hotel availability search and return normalized hotel/room dicts."""

    @abstractmethod
    async def get_hotel_details(self, hotel_codes: list[str]) -> tuple[list[dict[str, Any]], ProviderCheckResult]:
        """Fetch read-only static property content (images, facilities, address, coordinates)."""

    async def execute_booking(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        """Real bookings/cancellations are strictly disabled in Phase 3.7 read-only validation."""
        raise PermissionError(
            "Real booking, payment, cancellation, and transactional PreBook execution are disabled "
            "in read-only validation mode."
        )
