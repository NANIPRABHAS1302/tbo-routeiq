"""Comprehensive Mocked External Provider Integration Test Suite (Phase 3.7 §15).

Zero live external API calls are executed during pytest. Every scenario uses mocked
httpx responses to verify safety, normalization, status classification, redaction,
and RBAC enforcement.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import httpx
import pytest

from routeiq.api import app
from routeiq.db import get_connection
from routeiq.integrations.base_provider import ProviderStatus
from routeiq.integrations.config import DataSourceMode, IntegrationsConfig, TBOAirConfig, TBOHotelConfig
from routeiq.integrations.integration_service import IntegrationService
from routeiq.integrations.normalizer import normalize_tbo_search_results
from routeiq.integrations.tbo_air import TBOAirAuthAdapter
from routeiq.integrations.tbo_hotel import TBOHotelProvider
from routeiq.migrations import run_migrations
from routeiq.pricing import calculate_occupancy_pricing


def _make_cfg(
    *,
    base_url: str = "https://api.tbotechnology.in/TBOHolidays_HotelAPI",
    username: str = "demo_tbo_user_99",
    password: str = "DemoSecretPass!88",
    enabled: bool = True,
    air_url: str = "",
    air_user: str = "",
    air_pass: str = "",
) -> IntegrationsConfig:
    return IntegrationsConfig(
        hotel=TBOHotelConfig(
            base_url=base_url,
            username=username,
            password=password,
            enabled=enabled,
            environment="sandbox",
            connect_timeout_s=2.0,
            read_timeout_s=4.0,
            booking_enabled=False,
        ),
        air=TBOAirConfig(
            auth_url=air_url,
            username=air_user,
            password=air_pass,
            enabled=bool(air_url),
        ),
        default_mode=DataSourceMode.SYNTHETIC,
    )


class _MockResponse:
    def __init__(self, status_code: int, json_body: Any = None, raw_text: str = "") -> None:
        self.status_code = status_code
        self._json = json_body
        self.content = b"x" if (json_body is not None or raw_text) else b""
        self.text = raw_text

    def json(self) -> Any:
        if isinstance(self._json, Exception):
            raise self._json
        return self._json


def _patch_async_post(monkeypatch: pytest.MonkeyPatch, handler) -> list[str]:
    calls: list[str] = []

    async def _fake_post(self, url, *args, **kwargs):
        calls.append(str(url))
        return handler(str(url), kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "post", _fake_post)
    return calls


# 1 & 2. Missing credentials & Invalid configuration
def test_missing_credentials_and_invalid_config() -> None:
    cfg_missing = _make_cfg(base_url="", username="", password="")
    assert not cfg_missing.hotel.configured
    prov = TBOHotelProvider(cfg_missing)
    res = asyncio.run(prov.check_connectivity())
    assert res.status == ProviderStatus.NOT_CONFIGURED
    assert res.app_success is False

    cfg_bad_url = _make_cfg(base_url="not-a-valid-url", username="u", password="p")
    assert not cfg_bad_url.hotel.url_valid
    assert not cfg_bad_url.hotel.configured


# 3 & 4. Authentication success vs application-level auth failure (HTTP 200 != connected!)
def test_auth_success_and_app_level_auth_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _make_cfg()
    prov = TBOHotelProvider(cfg)

    _patch_async_post(
        monkeypatch,
        lambda url, kw: _MockResponse(200, {"Status": {"Code": 200, "Description": "Success"}, "CityList": [{"Code": "111124", "Name": "Bengaluru"}]}),
    )
    ok_res = asyncio.run(prov.check_connectivity())
    assert ok_res.status == ProviderStatus.CONNECTED
    assert ok_res.app_success is True
    assert ok_res.record_count == 1

    # HTTP 200 with Application Code 401 must NOT be marked connected!
    _patch_async_post(
        monkeypatch,
        lambda url, kw: _MockResponse(200, {"Status": {"Code": 401, "Description": "Invalid credentials demo_tbo_user_99"}}),
    )
    fail_res = asyncio.run(prov.check_connectivity())
    assert fail_res.status == ProviderStatus.AUTHENTICATION_FAILED
    assert fail_res.app_success is False
    assert "demo_tbo_user_99" not in fail_res.message


# 5, 6, 7, 8, 9. Timeout, HTTP 401, HTTP 403, HTTP 429, HTTP 500
@pytest.mark.parametrize(
    "http_code,expected_status,expected_calls",
    [
        (401, ProviderStatus.AUTHENTICATION_FAILED, 1),  # NEVER retry auth failure
        (403, ProviderStatus.ACCESS_RESTRICTED, 1),
        (429, ProviderStatus.RATE_LIMITED, 1),
        (500, ProviderStatus.PROVIDER_UNAVAILABLE, 2),  # Controlled single transient retry on 5xx
    ],
)
def test_http_error_classifications_and_no_auth_retry(
    monkeypatch: pytest.MonkeyPatch,
    http_code: int,
    expected_status: ProviderStatus,
    expected_calls: int,
) -> None:
    cfg = _make_cfg()
    prov = TBOHotelProvider(cfg)
    calls = _patch_async_post(monkeypatch, lambda url, kw: _MockResponse(http_code, {}))
    _, res = asyncio.run(prov._post_json("/CityList", {"CountryCode": "IN"}, request_type="CityList"))
    assert res.status == expected_status
    assert res.http_status == http_code
    assert res.app_success is False
    assert len(calls) == expected_calls


def test_provider_timeout_and_invalid_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _make_cfg()
    prov = TBOHotelProvider(cfg)

    def _raise_to(url, kw):
        raise httpx.TimeoutException("read timeout")

    _patch_async_post(monkeypatch, _raise_to)
    res_to = asyncio.run(prov.check_connectivity())
    assert res_to.status == ProviderStatus.NETWORK_UNAVAILABLE
    assert res_to.sanitized_error_category == "timeout"

    # Non-JSON response -> INVALID_REQUEST_SCHEMA
    _patch_async_post(monkeypatch, lambda url, kw: _MockResponse(200, ValueError("bad json")))
    res_bad = asyncio.run(prov.check_connectivity())
    assert res_bad.status == ProviderStatus.INVALID_REQUEST_SCHEMA


# 10, 12, 13, 14, 15, 16, 17. Empty inventory, normalization, missing fields, currency, cancellation & anti-double-charge
def test_normalization_preserves_currency_terms_unknowns_and_prevents_double_meal_charge(tmp_path: Path) -> None:
    hotel_results = [
        {
            "HotelCode": "1011646",
            "Currency": "USD",
            "Rooms": [
                {
                    "Name": ["Deluxe King Room"],
                    "BookingCode": "BC-001",
                    "Inclusion": "Breakfast Included",
                    "TotalFare": 148.50,
                    "TotalTax": 18.50,
                    "MealType": "BreakFast",
                    "IsRefundable": True,
                    "CancelPolicies": [{"FromDate": "13-02-2027 00:00:00", "ChargeType": "Percentage", "CancellationCharge": 100}],
                    "WithTransfers": False,
                    # Note: PaymentType intentionally omitted -> must stay None / unknown!
                },
                {
                    "Name": ["Standard Room"],
                    "BookingCode": "BC-002",
                    "TotalFare": 99.00,
                    "TotalTax": 11.00,
                    # MealType & IsRefundable omitted -> must remain None (not invented!)
                },
            ],
        }
    ]
    meta = {
        "1011646": {
            "HotelCode": "1011646",
            "HotelName": "Bengaluru Central Test Hotel",
            "Address": "<p>12 MG Road, Bengaluru</p>",
            "CityName": "Bengaluru",
            "CountryName": "India",
            "Latitude": "12.9716",
            "Longitude": "77.5946",
            "HotelRating": "FourStar",
            "Images": ["https://images.example.test/h1.jpg"],
            "HotelFacilities": ["Wi-Fi", "Pool"],
        }
    }

    records, offers, cov = normalize_tbo_search_results(
        hotel_results,
        hotel_metadata_by_code=meta,
        check_in="2027-02-15",
        check_out="2027-02-17",
        adults=2,
        children_ages=[8],
        inventory_source_label="TBO SANDBOX INVENTORY",
        latency_ms=420.0,
    )
    assert len(records) == 2
    r0, r1 = records[0], records[1]

    # Exact currency preservation (NEVER converted to INR)
    assert r0["currency"] == "USD"
    assert r0["total_payable"] == 148.50
    assert r0["base_price"] == 130.00
    assert r0["tax_amount"] == 18.50
    assert r0["meal_plan"] == "BB"
    assert r0["refundability"] is True
    assert r0["cancel_deadline_hrs"] == 48
    assert r0["payment_terms"] is None  # Unknown preserved, not invented
    assert r0["inventory_source"] == "TBO SANDBOX INVENTORY"
    assert r0["quote_includes_occupancy"] is True
    assert r0["quote_includes_meal"] is True
    assert r0["address"] == "12 MG Road, Bengaluru"

    # Missing commercial fields on r1 preserved explicitly as None
    assert r1["meal_plan"] is None
    assert r1["refundability"] is None
    assert cov["availability_field_coverage_pct"] == 100.0
    assert cov["payment_term_coverage_pct"] == 0.0

    # Anti-double-charge check: passing quote_includes_occupancy & quote_includes_meal -> 0 extra charges!
    db_file = tmp_path / "p37_price.db"
    run_migrations(db_file, seed_demo_accounts=False, include_india_extended=False, include_kaggle_curated=False)
    conn = get_connection(db_file)
    try:
        pr = calculate_occupancy_pricing(
            conn,
            hotel_code="HTL_BEN_001",
            base_nightly_minor=7425,
            check_in="2027-02-15",
            check_out="2027-02-17",
            adults=3,
            children_ages=[8],
            rooms_count=1,
            meal_plan_code="BB",
            supplier_quote_includes_occupancy=r0["quote_includes_occupancy"],
            supplier_quote_includes_meal=r0["quote_includes_meal"],
        )
        assert pr["extra_adult_minor"] == 0
        assert pr["child_charges_minor"] == 0
        assert pr["meal_total_minor"] == 0
    finally:
        conn.close()


# 10 & 18 & 19 & 20 & 21. Empty inventory in TBO_API mode (no silent synthetic), Air redaction, disabled booking
def test_empty_inventory_no_silent_fallback_air_redaction_and_disabled_booking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _make_cfg(
        air_url="https://xmloutapi.tboair.com/API/V1/Authenticate/ValidateAgency",
        air_user="air_user_1",
        air_pass="AirSecretPass!77",
    )
    svc = IntegrationService(cfg)

    def _mock_hotel_empty(url: str, kw: dict[str, Any]):
        if url.endswith("/CityList"):
            return _MockResponse(200, {"Status": {"Code": 200, "Description": "Success"}, "CityList": [{"Code": "111124", "Name": "Bengaluru"}]})
        if url.endswith("/TBOHotelCodeList"):
            return _MockResponse(200, {"Status": {"Code": 200, "Description": "Success"}, "Hotels": [{"HotelCode": "1011646", "HotelName": "H1"}]})
        if url.endswith("/Search"):
            return _MockResponse(200, {"Status": {"Code": 201, "Description": "No Available rooms for given criteria"}})
        if "ValidateAgency" in url:
            return _MockResponse(200, {"Status": 1, "TokenId": "SECRET-TOKEN-DO-NOT-LEAK-999"})
        return _MockResponse(404, {})

    _patch_async_post(monkeypatch, _mock_hotel_empty)

    out = asyncio.run(
        svc.fetch_tbo_hotel_cards(destination="Bengaluru", check_in="2027-02-15", check_out="2027-02-17")
    )
    assert out["available"] is True
    assert out["hotel_count"] == 0
    assert out["hotels"] == []  # Zero silent synthetic cards injected!
    assert out["inventory_label"] == "TBO SANDBOX INVENTORY"

    # Air token must NEVER appear in returned message or health snapshot
    air_res = asyncio.run(svc.test_air_auth())
    assert air_res.status == ProviderStatus.AUTHENTICATION_SUCCESS
    assert "SECRET-TOKEN-DO-NOT-LEAK-999" not in air_res.message
    assert "AirSecretPass!77" not in str(svc.status_dashboard())
    assert "DemoSecretPass!88" not in str(svc.status_dashboard())

    # Real booking execution must raise PermissionError
    with pytest.raises(PermissionError):
        asyncio.run(svc.hotel_provider.execute_booking())


# 20 & 22. API RBAC & Disabled Real Booking Endpoint
def test_integration_endpoints_rbac_and_disabled_booking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "p37_rbac.db"
    monkeypatch.setenv("ROUTEIQ_DB_PATH", str(db_file))
    monkeypatch.setenv("ROUTEIQ_DEMO_ADMIN_PW", "AdminP37#999")
    monkeypatch.setenv("ROUTEIQ_DEMO_GUEST_PW", "GuestP37#999")
    run_migrations(db_file, seed_demo_accounts=True, include_india_extended=False, include_kaggle_curated=False)

    client = TestClient(app)

    # Unauthenticated -> 401
    assert client.get("/api/integrations/status").status_code == 401
    assert client.get("/api/integrations/executive-summary").status_code == 401

    # Disabled live booking -> hard 403
    assert client.post("/api/integrations/book").status_code == 403

    # Guest -> 403 on integration status & executive summary
    r_g = client.post("/api/auth/login", json={"email": "guest@routeiq.local", "password": "GuestP37#999"})
    assert r_g.status_code == 200
    assert client.get("/api/integrations/status").status_code == 403
    assert client.get("/api/integrations/executive-summary").status_code == 403

    # Admin -> 200 with zero raw credentials leaked
    r_a = client.post("/api/auth/login", json={"email": "admin@routeiq.local", "password": "AdminP37#999"})
    assert r_a.status_code == 200
    r_st = client.get("/api/integrations/status")
    assert r_st.status_code == 200
    body = r_st.json()
    assert body["hotel_provider"]["capabilities"]["booking_enabled"] is False
    assert "password" not in str(body["hotel_provider"]).lower()
    r_ex = client.get("/api/integrations/executive-summary")
    assert r_ex.status_code == 200
    assert r_ex.json()["section_label"] == "B. Official TBO API Validation"
