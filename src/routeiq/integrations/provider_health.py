"""Provider Health Tracker, Circuit Breaker & Rate Limiter for External APIs (Phase 3.7).

Maintains sanitized operational telemetry for Admin & Executive dashboards without ever
storing credentials, raw tokens, Authorization headers, or confidential payloads.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import time
from typing import Any

from routeiq.integrations.base_provider import ProviderCheckResult, ProviderStatus


@dataclass
class ProviderHealthTracker:
    provider_name: str
    rpm_limit: int = 30
    failure_threshold: int = 3
    cooldown_seconds: float = 45.0

    _call_timestamps: deque[float] = field(default_factory=deque)
    _consecutive_failures: int = 0
    _circuit_open_until: float = 0.0
    _circuit_trips: int = 0

    # Sanitized telemetry counters (Executive & Admin dashboards)
    status: ProviderStatus = ProviderStatus.NOT_CONFIGURED
    last_successful_connection: str | None = None
    last_successful_inventory_retrieval: str | None = None
    last_latency_ms: float | None = None
    last_error_category: str | None = None
    successful_requests: int = 0
    failed_requests: int = 0
    returned_hotel_count: int = 0
    returned_room_offer_count: int = 0
    normalized_record_count: int = 0
    coverage_stats: dict[str, float | None] = field(
        default_factory=lambda: {
            "availability_field_coverage_pct": None,
            "cancellation_policy_coverage_pct": None,
            "payment_term_coverage_pct": None,
            "image_and_amenity_coverage_pct": None,
        }
    )
    recent_events: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=25))

    def _prune_window(self, now: float) -> None:
        cutoff = now - 60.0
        while self._call_timestamps and self._call_timestamps[0] < cutoff:
            self._call_timestamps.popleft()

    def is_circuit_open(self) -> bool:
        return time.monotonic() < self._circuit_open_until

    def allow_request(self) -> tuple[bool, str | None]:
        now = time.monotonic()
        if now < self._circuit_open_until:
            return False, "circuit_breaker_open"
        self._prune_window(now)
        if len(self._call_timestamps) >= self.rpm_limit:
            return False, "local_rate_limit_exceeded"
        self._call_timestamps.append(now)
        return True, None

    def record_result(
        self,
        result: ProviderCheckResult,
        *,
        is_inventory_fetch: bool = False,
        hotels_returned: int = 0,
        rooms_returned: int = 0,
        normalized_count: int = 0,
        coverage: dict[str, float | None] | None = None,
    ) -> None:
        ts = result.timestamp or datetime.now(timezone.utc).isoformat()
        self.status = result.status
        self.last_latency_ms = result.latency_ms
        self.last_error_category = result.sanitized_error_category

        if result.app_success and result.status in (ProviderStatus.CONNECTED, ProviderStatus.AUTHENTICATION_SUCCESS):
            self.successful_requests += 1
            self._consecutive_failures = 0
            self.last_successful_connection = ts
            if is_inventory_fetch and (hotels_returned > 0 or rooms_returned > 0):
                self.last_successful_inventory_retrieval = ts
                self.returned_hotel_count = hotels_returned
                self.returned_room_offer_count = rooms_returned
                self.normalized_record_count = normalized_count
                if coverage:
                    self.coverage_stats.update(coverage)
        else:
            self.failed_requests += 1
            # Do NOT trip circuit on benign empty-availability (201) responses
            if result.status not in (ProviderStatus.NOT_CONFIGURED, ProviderStatus.CONNECTED):
                self._consecutive_failures += 1
                if self._consecutive_failures >= self.failure_threshold:
                    self._circuit_open_until = time.monotonic() + self.cooldown_seconds
                    self._circuit_trips += 1
                    self._consecutive_failures = 0

        self.recent_events.appendleft(
            {
                "timestamp": ts,
                "correlation_id": result.correlation_id,
                "request_type": result.request_type,
                "status": result.status.value,
                "http_status": result.http_status,
                "app_status_code": result.app_status_code,
                "app_success": result.app_success,
                "record_count": result.record_count,
                "latency_ms": result.latency_ms,
                "error_category": result.sanitized_error_category,
            }
        )

    def snapshot(
        self,
        *,
        environment: str,
        configured: bool,
        enabled: bool,
        current_mode: str,
        search_capable: bool = True,
        details_capable: bool = True,
        prebook_capable: bool = False,
        booking_enabled: bool = False,
    ) -> dict[str, Any]:
        eff_status = self.status
        if not configured:
            eff_status = ProviderStatus.NOT_CONFIGURED
        elif eff_status == ProviderStatus.NOT_CONFIGURED:
            eff_status = ProviderStatus.CONFIGURED_UNVERIFIED

        return {
            "provider_name": self.provider_name,
            "environment": environment,
            "configuration_status": "CONFIGURED" if configured else "NOT_CONFIGURED",
            "provider_enabled": enabled,
            "authentication_status": eff_status.value,
            "capabilities": {
                "search": search_capable,
                "hotel_details": details_capable,
                "prebook": prebook_capable,
                "booking_enabled": booking_enabled,
            },
            "last_successful_connection": self.last_successful_connection,
            "last_successful_inventory_retrieval": self.last_successful_inventory_retrieval,
            "measured_response_latency_ms": self.last_latency_ms,
            "sanitized_error_category": self.last_error_category,
            "current_inventory_mode": current_mode,
            "circuit_open": self.is_circuit_open(),
            "circuit_trips": self._circuit_trips,
            "successful_requests": self.successful_requests,
            "failed_requests": self.failed_requests,
            "returned_hotel_count": self.returned_hotel_count if self.successful_requests > 0 else None,
            "returned_room_offer_count": self.returned_room_offer_count if self.successful_requests > 0 else None,
            "normalized_record_count": self.normalized_record_count if self.successful_requests > 0 else None,
            "coverage": self.coverage_stats,
            "recent_events": list(self.recent_events)[:10],
        }
