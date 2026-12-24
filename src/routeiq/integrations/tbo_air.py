"""Isolated TBO Air API Authentication Readiness Module (Phase 3.7 §14).

Scoped strictly to documented agency authentication validation
(`https://xmloutapi.tboair.com/API/V1/Authenticate/ValidateAgency`) when configured.
Does NOT implement flight booking, ticketing, or cancellations, and NEVER delays or
couples with Hotel API integration. Never logs or returns authentication tokens.
"""

from __future__ import annotations

from datetime import datetime, timezone
import time
import uuid

import httpx

from routeiq.integrations.base_provider import ProviderCheckResult, ProviderStatus
from routeiq.integrations.config import IntegrationsConfig
from routeiq.integrations.provider_health import ProviderHealthTracker


class TBOAirAuthAdapter:
    provider_name = "TBO_AIR_API"

    def __init__(self, config: IntegrationsConfig, health: ProviderHealthTracker | None = None) -> None:
        self.config = config
        self.health = health or ProviderHealthTracker(provider_name=self.provider_name)

    async def validate_agency(self) -> ProviderCheckResult:
        """Isolated non-transactional agency authentication check when TBO Air env vars are configured."""
        corr_id = f"corr-tboair-{uuid.uuid4().hex[:8]}"
        ts = datetime.now(timezone.utc).isoformat()
        acfg = self.config.air

        if not acfg.configured:
            res = ProviderCheckResult(
                provider_name=self.provider_name,
                environment="unconfirmed",
                request_type="ValidateAgency",
                status=ProviderStatus.NOT_CONFIGURED,
                http_status=None,
                app_status_code=None,
                app_success=False,
                latency_ms=None,
                correlation_id=corr_id,
                sanitized_error_category="not_configured",
                message="TBO Air credentials are not configured in .env (isolated from Hotel API).",
                timestamp=ts,
            )
            self.health.record_result(res)
            return res

        payload = {
            "ClientId": acfg.client_id or "ApiIntegrationNew",
            "UserName": acfg.username,
            "Password": acfg.password,
            "EndUserIp": "127.0.0.1",
        }
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(acfg.read_timeout_s, connect=acfg.connect_timeout_s),
                verify=True,
            ) as client:
                resp = await client.post(
                    acfg.auth_url,
                    json=payload,
                    headers={"Accept": "application/json", "Content-Type": "application/json"},
                )
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            if not (200 <= resp.status_code < 300):
                p_st = ProviderStatus.AUTHENTICATION_FAILED if resp.status_code == 401 else ProviderStatus.PROVIDER_UNAVAILABLE
                res = ProviderCheckResult(
                    provider_name=self.provider_name,
                    environment="sandbox" if "test" in acfg.auth_url.lower() else "unconfirmed",
                    request_type="ValidateAgency",
                    status=p_st,
                    http_status=resp.status_code,
                    app_status_code=None,
                    app_success=False,
                    latency_ms=ms,
                    correlation_id=corr_id,
                    sanitized_error_category=f"http_{resp.status_code}",
                    message=f"TBO Air ValidateAgency returned HTTP {resp.status_code}.",
                    timestamp=ts,
                )
                self.health.record_result(res)
                return res

            body = resp.json() if resp.content else {}
            # TBO Air returns Status == 1 and TokenId (NEVER expose TokenId!)
            app_st = body.get("Status") if isinstance(body, dict) else None
            has_token = bool(isinstance(body, dict) and body.get("TokenId"))
            if app_st == 1 and has_token:
                res = ProviderCheckResult(
                    provider_name=self.provider_name,
                    environment="sandbox" if "xmloutapi" in acfg.auth_url.lower() else "unconfirmed",
                    request_type="ValidateAgency",
                    status=ProviderStatus.AUTHENTICATION_SUCCESS,
                    http_status=resp.status_code,
                    app_status_code=app_st,
                    app_success=True,
                    latency_ms=ms,
                    correlation_id=corr_id,
                    message=f"TBO Air agency authentication succeeded in {ms} ms (token redacted).",
                    timestamp=ts,
                )
            else:
                res = ProviderCheckResult(
                    provider_name=self.provider_name,
                    environment="unconfirmed",
                    request_type="ValidateAgency",
                    status=ProviderStatus.AUTHENTICATION_FAILED,
                    http_status=resp.status_code,
                    app_status_code=app_st,
                    app_success=False,
                    latency_ms=ms,
                    correlation_id=corr_id,
                    sanitized_error_category="air_auth_rejected",
                    message="TBO Air ValidateAgency rejected credentials or access.",
                    timestamp=ts,
                )
            self.health.record_result(res)
            return res
        except Exception as exc:
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            res = ProviderCheckResult(
                provider_name=self.provider_name,
                environment="unconfirmed",
                request_type="ValidateAgency",
                status=ProviderStatus.NETWORK_UNAVAILABLE,
                http_status=502,
                app_status_code=None,
                app_success=False,
                latency_ms=ms,
                correlation_id=corr_id,
                sanitized_error_category=type(exc).__name__,
                message=f"TBO Air unreachable ({type(exc).__name__}).",
                timestamp=ts,
            )
            self.health.record_result(res)
            return res
