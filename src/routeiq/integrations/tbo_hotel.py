"""Official Async TBO Hotel API v2.1 Read-Only Provider Adapter (Phase 3.7).

Documented read-only endpoints supported:
- `POST {base_url}/CityList`           (destination city code lookup)
- `POST {base_url}/TBOHotelCodeList`   (city hotel codes & basic static metadata)
- `POST {base_url}/Hoteldetails`       (detailed property content, images, facilities, coords)
- `POST {base_url}/Search`             (live room availability, fares, taxes, cancellation, meals)

Safety guarantees:
- Strictly READ-ONLY: NEVER executes `Book`, `Cancel`, payment, or transactional `PreBook`.
- Uses async `httpx.AsyncClient` with explicit connect/read timeouts, TLS `verify=True`,
  connection pooling, correlation IDs, circuit breaker & local RPM limiter.
- Controlled single retry ONLY on transient network/5xx read-only errors — NEVER retries
  HTTP 401/403 authentication failures!
- Separates HTTP-level 200 from application-level `Status.Code == 200`.
- Sanitizes all errors & logs; never leaks usernames, passwords, tokens, or Authorization headers.
"""

from __future__ import annotations

from datetime import datetime, timezone
import time
from typing import Any
import uuid

import httpx

from routeiq.integrations.base_provider import BaseHotelProvider, ProviderCheckResult, ProviderStatus
from routeiq.integrations.config import IntegrationsConfig
from routeiq.integrations.normalizer import normalize_tbo_search_results
from routeiq.integrations.provider_health import ProviderHealthTracker

# Common destination aliases matching TBO's CityList naming (e.g., "Bengaluru/Bangalore")
_CITY_MATCH_ALIASES: dict[str, tuple[str, ...]] = {
    "bengaluru": ("bengaluru", "bangalore"),
    "bangalore": ("bengaluru", "bangalore"),
    "hyderabad": ("hyderabad",),
    "goa": ("goa", "north goa", "panaji"),
    "dubai": ("dubai",),
    "singapore": ("singapore",),
    "mumbai": ("mumbai", "bombay"),
    "new delhi": ("delhi", "new delhi"),
    "delhi": ("delhi", "new delhi"),
    "chennai": ("chennai", "madras"),
    "jaipur": ("jaipur",),
    "pune": ("pune",),
}

_DESTINATION_COUNTRY: dict[str, str] = {
    "dubai": "AE",
    "singapore": "SG",
    "london": "GB",
    "paris": "FR",
    "tokyo": "JP",
    "new york": "US",
    "bangkok": "TH",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class TBOHotelProvider(BaseHotelProvider):
    provider_name = "TBO_HOTEL_API"

    def __init__(self, config: IntegrationsConfig, health: ProviderHealthTracker | None = None) -> None:
        self.config = config
        self.health = health or ProviderHealthTracker(provider_name=self.provider_name)
        self._city_cache: dict[str, list[dict[str, Any]]] = {}  # country_code -> CityList (non-sensitive reference)
        self._hotel_meta_cache: dict[str, dict[str, Any]] = {}  # hotel_code -> basic metadata (in-memory only)

    def _timeout(self) -> httpx.Timeout:
        return httpx.Timeout(
            connect=self.config.hotel.connect_timeout_s,
            read=self.config.hotel.read_timeout_s,
            write=self.config.hotel.connect_timeout_s,
            pool=self.config.hotel.connect_timeout_s,
        )

    def _classify_http_failure(self, status_code: int) -> tuple[ProviderStatus, str]:
        if status_code == 401:
            return ProviderStatus.AUTHENTICATION_FAILED, "http_401_unauthorized"
        if status_code == 403:
            return ProviderStatus.ACCESS_RESTRICTED, "http_403_access_restricted"
        if status_code == 429:
            return ProviderStatus.RATE_LIMITED, "http_429_rate_limited"
        if status_code in (400, 422):
            return ProviderStatus.INVALID_REQUEST_SCHEMA, f"http_{status_code}_invalid_request"
        return ProviderStatus.PROVIDER_UNAVAILABLE, f"http_{status_code}_provider_error"

    async def _post_json(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        request_type: str,
        allow_transient_retry: bool = True,
    ) -> tuple[dict[str, Any] | None, ProviderCheckResult]:
        corr_id = f"corr-tbo-{uuid.uuid4().hex[:10]}"
        ts = _now_iso()
        hcfg = self.config.hotel

        if not hcfg.configured:
            res = ProviderCheckResult(
                provider_name=self.provider_name,
                environment=hcfg.environment,
                request_type=request_type,
                status=ProviderStatus.NOT_CONFIGURED,
                http_status=None,
                app_status_code=None,
                app_success=False,
                latency_ms=None,
                correlation_id=corr_id,
                sanitized_error_category="not_configured",
                message="TBO Hotel API URL or credentials are missing.",
                timestamp=ts,
            )
            self.health.record_result(res)
            return None, res

        allowed, gate_reason = self.health.allow_request()
        if not allowed:
            st = ProviderStatus.RATE_LIMITED if gate_reason == "local_rate_limit_exceeded" else ProviderStatus.PROVIDER_UNAVAILABLE
            res = ProviderCheckResult(
                provider_name=self.provider_name,
                environment=hcfg.environment,
                request_type=request_type,
                status=st,
                http_status=None,
                app_status_code=None,
                app_success=False,
                latency_ms=0.0,
                correlation_id=corr_id,
                sanitized_error_category=gate_reason,
                message=f"Outbound TBO request blocked by local guardrail ({gate_reason}).",
                timestamp=ts,
            )
            return None, res

        url = f"{hcfg.base_url.rstrip('/')}{path}"
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-Correlation-ID": corr_id,
        }
        max_attempts = 2 if allow_transient_retry else 1
        last_res: ProviderCheckResult | None = None

        async with httpx.AsyncClient(
            timeout=self._timeout(),
            verify=True,
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        ) as client:
            for attempt in range(max_attempts):
                t0 = time.perf_counter()
                try:
                    resp = await client.post(
                        url,
                        json=payload,
                        auth=(hcfg.username, hcfg.password),
                        headers=headers,
                    )
                    latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)

                    if not (200 <= resp.status_code < 300):
                        pstatus, err_cat = self._classify_http_failure(resp.status_code)
                        last_res = ProviderCheckResult(
                            provider_name=self.provider_name,
                            environment=hcfg.environment,
                            request_type=request_type,
                            status=pstatus,
                            http_status=resp.status_code,
                            app_status_code=None,
                            app_success=False,
                            latency_ms=latency_ms,
                            correlation_id=corr_id,
                            sanitized_error_category=err_cat,
                            message=self.config.redact(f"TBO Hotel API returned HTTP {resp.status_code} ({err_cat})."),
                            timestamp=_now_iso(),
                        )
                        # NEVER retry auth/403/429/400 errors; only retry transient 5xx once
                        if resp.status_code >= 500 and attempt + 1 < max_attempts:
                            continue
                        self.health.record_result(last_res)
                        return None, last_res

                    try:
                        body = resp.json()
                    except ValueError:
                        last_res = ProviderCheckResult(
                            provider_name=self.provider_name,
                            environment=hcfg.environment,
                            request_type=request_type,
                            status=ProviderStatus.INVALID_REQUEST_SCHEMA,
                            http_status=resp.status_code,
                            app_status_code=None,
                            app_success=False,
                            latency_ms=latency_ms,
                            correlation_id=corr_id,
                            sanitized_error_category="invalid_json_response",
                            message="TBO Hotel API returned non-JSON payload.",
                            timestamp=_now_iso(),
                        )
                        self.health.record_result(last_res)
                        return None, last_res

                    if not isinstance(body, dict):
                        last_res = ProviderCheckResult(
                            provider_name=self.provider_name,
                            environment=hcfg.environment,
                            request_type=request_type,
                            status=ProviderStatus.INVALID_REQUEST_SCHEMA,
                            http_status=resp.status_code,
                            app_status_code=None,
                            app_success=False,
                            latency_ms=latency_ms,
                            correlation_id=corr_id,
                            sanitized_error_category="unexpected_response_type",
                            message="TBO Hotel API response root is not a JSON object.",
                            timestamp=_now_iso(),
                        )
                        self.health.record_result(last_res)
                        return None, last_res

                    # Separate HTTP 200 from application-level Status.Code!
                    st_obj = body.get("Status") or body.get("ErrorCode") or {}
                    app_code = st_obj.get("Code") if isinstance(st_obj, dict) else None
                    if app_code is None and isinstance(st_obj, dict):
                        app_code = st_obj.get("ErrorCode")
                    app_desc = str(
                        (st_obj.get("Description") or st_obj.get("ErrorMessage") or "")
                        if isinstance(st_obj, dict)
                        else ""
                    )

                    code_int: int | None = None
                    try:
                        if app_code is not None:
                            code_int = int(app_code)
                    except (TypeError, ValueError):
                        code_int = None

                    # TBO app codes: 200 = Success, 201 = No Available Rooms (valid auth + valid empty inventory!),
                    # 401/300/etc. = auth or request failure
                    if code_int == 200:
                        ok_res = ProviderCheckResult(
                            provider_name=self.provider_name,
                            environment=hcfg.environment,
                            request_type=request_type,
                            status=ProviderStatus.CONNECTED,
                            http_status=resp.status_code,
                            app_status_code=code_int,
                            app_success=True,
                            latency_ms=latency_ms,
                            correlation_id=corr_id,
                            message=self.config.redact(f"TBO {request_type} succeeded (App Code 200) in {latency_ms} ms."),
                            timestamp=_now_iso(),
                        )
                        return body, ok_res
                    if code_int == 201:
                        empty_res = ProviderCheckResult(
                            provider_name=self.provider_name,
                            environment=hcfg.environment,
                            request_type=request_type,
                            status=ProviderStatus.CONNECTED,
                            http_status=resp.status_code,
                            app_status_code=201,
                            app_success=True,
                            latency_ms=latency_ms,
                            record_count=0,
                            correlation_id=corr_id,
                            message=self.config.redact(f"TBO {request_type} authenticated (App Code 201: no available rooms for criteria)."),
                            timestamp=_now_iso(),
                        )
                        return body, empty_res
                    if code_int in (401, 403):
                        p_st = ProviderStatus.AUTHENTICATION_FAILED if code_int == 401 else ProviderStatus.ACCESS_RESTRICTED
                        err_res = ProviderCheckResult(
                            provider_name=self.provider_name,
                            environment=hcfg.environment,
                            request_type=request_type,
                            status=p_st,
                            http_status=resp.status_code,
                            app_status_code=code_int,
                            app_success=False,
                            latency_ms=latency_ms,
                            correlation_id=corr_id,
                            sanitized_error_category=f"app_code_{code_int}",
                            message=self.config.redact(f"TBO application-level rejection ({code_int}): {app_desc}"),
                            timestamp=_now_iso(),
                        )
                        self.health.record_result(err_res)
                        return None, err_res

                    # Any other non-200 application code (e.g., 300/400/500)
                    err_res = ProviderCheckResult(
                        provider_name=self.provider_name,
                        environment=hcfg.environment,
                        request_type=request_type,
                        status=ProviderStatus.INVALID_REQUEST_SCHEMA if (code_int and 300 <= code_int < 500) else ProviderStatus.PROVIDER_UNAVAILABLE,
                        http_status=resp.status_code,
                        app_status_code=app_code,
                        app_success=False,
                        latency_ms=latency_ms,
                        correlation_id=corr_id,
                        sanitized_error_category=f"app_status_{app_code or 'missing'}",
                        message=self.config.redact(f"TBO application status {app_code}: {app_desc or 'Unexpected response schema'}"),
                        timestamp=_now_iso(),
                    )
                    self.health.record_result(err_res)
                    return None, err_res

                except httpx.TimeoutException:
                    latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                    last_res = ProviderCheckResult(
                        provider_name=self.provider_name,
                        environment=hcfg.environment,
                        request_type=request_type,
                        status=ProviderStatus.NETWORK_UNAVAILABLE,
                        http_status=504,
                        app_status_code=None,
                        app_success=False,
                        latency_ms=latency_ms,
                        correlation_id=corr_id,
                        sanitized_error_category="timeout",
                        message=f"TBO {request_type} timed out after {latency_ms} ms.",
                        timestamp=_now_iso(),
                    )
                    if attempt + 1 < max_attempts:
                        continue
                    self.health.record_result(last_res)
                    return None, last_res
                except httpx.HTTPError as exc:
                    latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                    last_res = ProviderCheckResult(
                        provider_name=self.provider_name,
                        environment=hcfg.environment,
                        request_type=request_type,
                        status=ProviderStatus.NETWORK_UNAVAILABLE,
                        http_status=502,
                        app_status_code=None,
                        app_success=False,
                        latency_ms=latency_ms,
                        correlation_id=corr_id,
                        sanitized_error_category=type(exc).__name__,
                        message=self.config.redact(f"Network error contacting TBO ({type(exc).__name__})."),
                        timestamp=_now_iso(),
                    )
                    self.health.record_result(last_res)
                    return None, last_res

        assert last_res is not None
        return None, last_res

    async def check_connectivity(self) -> ProviderCheckResult:
        """Minimal read-only connectivity & app-level auth check via `/CityList` (IN)."""
        body, res = await self._post_json(
            "/CityList",
            {"CountryCode": "IN"},
            request_type="CityList_AuthCheck",
            allow_transient_retry=False,
        )
        if body is not None and res.app_success:
            cities = body.get("CityList") or []
            res.record_count = len(cities)
            res.status = ProviderStatus.CONNECTED
            self._city_cache["IN"] = cities
            self.health.record_result(res, is_inventory_fetch=False)
        return res

    async def lookup_city_code(self, destination: str, country_code: str = "IN") -> tuple[str | None, ProviderCheckResult]:
        dest_low = (destination or "").strip().lower()
        cc = _DESTINATION_COUNTRY.get(dest_low, country_code.upper())
        cities = self._city_cache.get(cc)
        if cities is None:
            body, res = await self._post_json("/CityList", {"CountryCode": cc}, request_type="CityList")
            if body is None or not res.app_success:
                return None, res
            cities = body.get("CityList") or []
            self._city_cache[cc] = cities
            res.record_count = len(cities)
            self.health.record_result(res)
        else:
            res = ProviderCheckResult(
                provider_name=self.provider_name,
                environment=self.config.hotel.environment,
                request_type="CityList_Cache",
                status=ProviderStatus.CONNECTED,
                http_status=200,
                app_status_code=200,
                app_success=True,
                latency_ms=0.1,
                record_count=len(cities),
                timestamp=_now_iso(),
            )

        aliases = _CITY_MATCH_ALIASES.get(dest_low, (dest_low,))
        for c in cities:
            cname = str(c.get("Name") or "").lower()
            if any(al in cname for al in aliases if al):
                return str(c.get("Code")), res
        return None, res

    async def get_hotel_details(self, hotel_codes: list[str]) -> tuple[list[dict[str, Any]], ProviderCheckResult]:
        clean_codes = [str(c).strip() for c in hotel_codes if str(c).strip()][:10]
        if not clean_codes:
            return [], ProviderCheckResult(
                provider_name=self.provider_name,
                environment=self.config.hotel.environment,
                request_type="Hoteldetails",
                status=ProviderStatus.INVALID_REQUEST_SCHEMA,
                http_status=None,
                app_status_code=None,
                app_success=False,
                latency_ms=0.0,
                sanitized_error_category="empty_hotel_codes",
                message="No hotel codes provided for Hoteldetails lookup.",
                timestamp=_now_iso(),
            )

        body, res = await self._post_json(
            "/Hoteldetails",
            {"Hotelcodes": ",".join(clean_codes), "Language": "en"},
            request_type="Hoteldetails",
        )
        if body is None or not res.app_success:
            return [], res
        details = body.get("HotelDetails") or []
        for d in details:
            if isinstance(d, dict) and d.get("HotelCode"):
                self._hotel_meta_cache[str(d["HotelCode"])] = d
        res.record_count = len(details)
        self.health.record_result(res)
        return details, res

    async def search_hotels(
        self,
        *,
        destination: str,
        check_in: str,
        check_out: str,
        adults: int = 2,
        children_ages: list[int] | None = None,
        rooms_count: int = 1,
        max_hotels: int = 35,
    ) -> tuple[list[dict[str, Any]], ProviderCheckResult]:
        """Run read-only CityList -> TBOHotelCodeList -> Search -> optional Hoteldetails enrichment."""
        city_code, city_res = await self.lookup_city_code(destination)
        if not city_code:
            return [], city_res

        # 1. Fetch city hotel codes & basic static metadata
        list_body, list_res = await self._post_json(
            "/TBOHotelCodeList",
            {"CityCode": city_code, "IsDetailedResponse": "false"},
            request_type="TBOHotelCodeList",
        )
        if list_body is None or not list_res.app_success:
            return [], list_res

        raw_hotels = (list_body.get("Hotels") or [])[: max(5, min(max_hotels, 50))]
        codes: list[str] = []
        meta_by_code: dict[str, dict[str, Any]] = {}
        for h in raw_hotels:
            if isinstance(h, dict) and h.get("HotelCode"):
                hc = str(h["HotelCode"])
                codes.append(hc)
                meta_by_code[hc] = h
                self._hotel_meta_cache[hc] = h

        if not codes:
            list_res.record_count = 0
            list_res.message = f"No hotel codes returned by TBO for destination '{destination}'."
            return [], list_res

        # 2. Execute read-only live /Search across batch of hotel codes
        c_ages = [int(a) for a in (children_ages or [])]
        pax_rooms = [
            {
                "Adults": max(1, int(adults) // max(1, rooms_count)),
                "Children": len(c_ages) if i == 0 else 0,
                "ChildrenAges": c_ages if i == 0 else [],
            }
            for i in range(max(1, min(rooms_count, 5)))
        ]
        search_payload = {
            "CheckIn": check_in,
            "CheckOut": check_out,
            "HotelCodes": ",".join(codes),
            "GuestNationality": "IN",
            "PaxRooms": pax_rooms,
            "ResponseTime": min(10.0, self.config.hotel.read_timeout_s),
            "IsDetailedResponse": True,
            "Filters": {"Refundable": False, "NoOfRooms": 0, "MealType": "All"},
        }
        s_body, s_res = await self._post_json("/Search", search_payload, request_type="Search")
        if s_body is None or not s_res.app_success:
            return [], s_res

        hotel_results = s_body.get("HotelResult") or []
        if not hotel_results:
            s_res.record_count = 0
            self.health.record_result(s_res, is_inventory_fetch=True, hotels_returned=0, rooms_returned=0, normalized_count=0)
            return [], s_res

        # 3. Enrich top returned properties via read-only /Hoteldetails for images & facilities
        ret_codes = [str(h.get("HotelCode")) for h in hotel_results[:5] if h.get("HotelCode")]
        if ret_codes:
            details_list, _ = await self.get_hotel_details(ret_codes)
            for d in details_list:
                hc = str(d.get("HotelCode") or "")
                if hc:
                    meta_by_code[hc] = {**meta_by_code.get(hc, {}), **d}

        normalized, _offers, coverage = normalize_tbo_search_results(
            hotel_results,
            hotel_metadata_by_code=meta_by_code,
            check_in=check_in,
            check_out=check_out,
            adults=adults,
            children_ages=c_ages,
            inventory_source_label=self.config.hotel.inventory_label,
            latency_ms=s_res.latency_ms or 0.0,
        )
        s_res.record_count = len(normalized)
        s_res.details = {
            "returned_hotels": len(hotel_results),
            "returned_room_offers": len(normalized),
            "coverage": coverage,
        }
        self.health.record_result(
            s_res,
            is_inventory_fetch=True,
            hotels_returned=len(hotel_results),
            rooms_returned=len(normalized),
            normalized_count=len(normalized),
            coverage=coverage,
        )
        return normalized, s_res
