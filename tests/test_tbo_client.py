"""Unit tests for the read-only TBO Sandbox Hotel API v2.1 adapter & settings endpoints.

Covers:
1. Missing config fallback (returns empty live offers + synthetic_fallback mode with zero errors).
2. Timeout fallback (mocked httpx.TimeoutException gracefully degrades to synthetic_fallback).
3. Credential redaction on GET /api/tbo-settings and POST /api/tbo-test (raw password never exposed).
"""

from __future__ import annotations

from fastapi.testclient import TestClient
import httpx
import pytest

import routeiq.api as api_mod
import routeiq.tbo_client as tbo_mod
from routeiq.tbo_client import TBOConfig, search_tbo_hotels


def test_tbo_missing_config_falls_back_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing credentials or disabled flag must fall back to synthetic layer with zero outbound calls."""
    called = False

    def _fail_if_called(*args, **kwargs):  # pragma: no cover
        nonlocal called
        called = True
        raise AssertionError("httpx.post should not be called when unconfigured")

    monkeypatch.setattr(httpx, "post", _fail_if_called)

    cfg = TBOConfig(base_url="", username="", password="", enabled=True)
    offers, meta = search_tbo_hotels(cfg, check_in="2027-02-15", check_out="2027-02-17")
    assert offers == []
    assert meta["source"] == "synthetic_fallback"
    assert meta["reason"] == "not_configured"
    assert cfg.mode == "synthetic_fallback"
    assert cfg.status_badge == "NOT_CONFIGURED"
    assert called is False


def test_tbo_timeout_falls_back_gracefully(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulated 4-second httpx TimeoutException must degrade safely to synthetic_fallback without crashing."""
    def _raise_timeout(*args, **kwargs):
        assert kwargs.get("timeout") == 4.0
        raise httpx.TimeoutException("Read timed out after 4s")

    monkeypatch.setattr(httpx, "post", _raise_timeout)

    cfg = TBOConfig(
        base_url="https://sandbox.example.invalid/TBOHolidays_HotelAPI",
        username="tbo_sandbox_user",
        password="SuperSecretPassword!99",
        enabled=True,
    )
    offers, meta = search_tbo_hotels(cfg, check_in="2027-02-15", check_out="2027-02-17")
    assert offers == []
    assert meta["source"] == "synthetic_fallback"
    assert meta["reason"] == "timeout_fallback"
    assert cfg.status_badge == "DEGRADED"

    res = tbo_mod.test_tbo_connection(cfg)
    assert res["ok"] is False
    assert res["status_code"] == 504
    assert "SuperSecretPassword!99" not in res["message"]
    assert "tbo_sandbox_user" not in res["message"]


def test_tbo_settings_redacts_credentials_and_never_exposes_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /api/tbo-settings and POST /api/tbo-settings must never return raw password."""
    # Prevent writing to repo .env during test execution
    monkeypatch.setattr(api_mod, "persist_tbo_config_to_dotenv", lambda cfg: True)
    orig_cfg = api_mod._tbo_config
    api_mod._tbo_config = TBOConfig()

    try:
        client = TestClient(api_mod.app)
        headers = {"X-RouteIQ-Role": "admin"}

        secret_pw = "MyUltraSecretTboPass#2027"
        secret_user = "tbo_partner_demo99"

        r_post = client.post(
            "/api/tbo-settings",
            json={
                "base_url": "https://api.tbotechnology.in/TBOHolidays_HotelAPI/",
                "username": secret_user,
                "password": secret_pw,
                "enabled": True,
            },
            headers=headers,
        )
        assert r_post.status_code == 200
        assert secret_pw not in r_post.text
        assert secret_user not in r_post.text

        r_get = client.get("/api/tbo-settings", headers=headers)
        assert r_get.status_code == 200
        data = r_get.json()
        assert data["enabled"] is True
        assert data["configured"] is True
        assert data["mode"] == "live_sandbox"
        assert data["base_url"] == "https://api.tbotechnology.in/TBOHolidays_HotelAPI"
        assert "password" not in data
        assert secret_pw not in r_get.text
        assert secret_user not in r_get.text
        assert data["username_masked"].startswith("tb") and data["username_masked"].endswith("99")
        assert "*" in data["username_masked"]
    finally:
        api_mod._tbo_config = orig_cfg
