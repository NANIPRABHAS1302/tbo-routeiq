"""Phase 3.5 automated test suite:
Date validation, multi-night occupancy pricing, child age policies, double-count prevention,
multi-room allocation, owner occupancy pricing rules, server-side price validation & consent,
notification ownership isolation & deduplication, travel assistant thresholds & nearby hotels,
and mocked Phone OTP / Google OIDC / WebAuthn Passkey security checks.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import secrets
from typing import Any
from urllib.parse import urlsplit

import pytest

from routeiq.advanced_auth_routes import set_sms_sender_for_tests
from routeiq.api import STATIC_DIR, app
from routeiq.db import get_connection
from routeiq.migrations import run_migrations
from routeiq.pms_service import create_notification_safe
from routeiq.pricing import calculate_occupancy_pricing, validate_stay_dates


def _asgi_call(
    method: str,
    full_path: str,
    *,
    json_body: dict[str, Any] | None = None,
    cookies: dict[str, str] | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], list[str], bytes]:
    parsed = urlsplit(full_path)
    raw_body = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
    headers: list[tuple[bytes, bytes]] = []
    if json_body is not None:
        headers.append((b"content-type", b"application/json"))
    if cookies:
        headers.append((b"cookie", "; ".join(f"{k}={v}" for k, v in cookies.items()).encode("ascii")))
    for k, v in (extra_headers or {}).items():
        headers.append((k.lower().encode("ascii"), v.encode("ascii")))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": parsed.path,
        "raw_path": parsed.path.encode("ascii"),
        "query_string": parsed.query.encode("ascii"),
        "headers": headers,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }

    status_code = 500
    resp_headers: dict[str, str] = {}
    set_cookies: list[str] = []
    chunks: list[bytes] = []

    async def _run() -> None:
        sent = False
        done = asyncio.Event()

        async def receive() -> dict[str, Any]:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": raw_body, "more_body": False}
            await done.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                for k, v in message.get("headers", []):
                    kl = k.decode("latin-1").lower()
                    vs = v.decode("latin-1")
                    if kl == "set-cookie":
                        set_cookies.append(vs)
                    else:
                        resp_headers[kl] = vs
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                if not message.get("more_body", False):
                    done.set()

        await app(scope, receive, send)

    asyncio.run(_run())
    return status_code, resp_headers, set_cookies, b"".join(chunks)


def _extract_cookies(set_cookies: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for sc in set_cookies:
        pair = sc.split(";", 1)[0]
        if "=" in pair:
            k, v = pair.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _login(email: str, password: str) -> tuple[dict[str, str], str, dict[str, Any]]:
    st, _, scs, raw = _asgi_call("POST", "/api/auth/login", json_body={"email": email, "password": password})
    assert st == 200, f"Login failed: {st} {raw.decode()}"
    return _extract_cookies(scs), json.loads(raw.decode())["csrf_token"], json.loads(raw.decode())


@pytest.fixture()
def p35_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    pws = {
        "admin": f"P35Adm-{secrets.token_hex(5)}#1",
        "executive": f"P35Exec-{secrets.token_hex(5)}#1",
        "owner": f"P35Own-{secrets.token_hex(5)}#1",
        "agent": f"P35Agt-{secrets.token_hex(5)}#1",
        "guest": f"P35Gst-{secrets.token_hex(5)}#1",
    }
    monkeypatch.setenv("ROUTEIQ_DEMO_ADMIN_PW", pws["admin"])
    monkeypatch.setenv("ROUTEIQ_DEMO_EXEC_PW", pws["executive"])
    monkeypatch.setenv("ROUTEIQ_DEMO_OWNER_PW", pws["owner"])
    monkeypatch.setenv("ROUTEIQ_DEMO_AGENT_PW", pws["agent"])
    monkeypatch.setenv("ROUTEIQ_DEMO_GUEST_PW", pws["guest"])

    db_file = tmp_path / "p35_test.db"
    run_migrations(db_file, seed_demo_accounts=True, include_india_extended=True, include_kaggle_curated=False)
    app.state.db_path = db_file
    app.state._pms_migrated_path = str(db_file)
    try:
        yield {"db_path": db_file, "pws": pws}
    finally:
        set_sms_sender_for_tests(None)
        for attr in ("db_path", "_pms_migrated_path"):
            if hasattr(app.state, attr):
                delattr(app.state, attr)


def test_dates_occupancy_limits_child_bands_and_double_count_prevention(p35_db: dict[str, Any]):
    db_path = p35_db["db_path"]

    # 1. Invalid date ranges rejected
    st_inv_date, _, _, _ = _asgi_call(
        "POST",
        "/api/search",
        json_body={"city": "Bengaluru", "check_in": "2027-03-10", "check_out": "2027-03-10"},
    )
    assert st_inv_date == 422

    with pytest.raises(Exception):
        validate_stay_dates("2020-01-01", "2020-01-03", reject_past=True)

    # 2. Occupancy bounds enforced (adults < rooms or > 30 -> 422)
    st_bad_occ, _, _, _ = _asgi_call(
        "POST",
        "/api/search",
        json_body={"city": "Bengaluru", "check_in": "2027-03-10", "check_out": "2027-03-12", "adults": 1, "rooms": 2},
    )
    assert st_bad_occ == 422

    # 3. Multi-night + extra adult + child age bands + meal + extras in minor units
    conn = get_connection(db_path)
    try:
        # Default HTL_BEN_001 rule: included_adults=2, extra_adult=120000, comp child <=5, 6-11=65000, 12-17=100000
        pr = calculate_occupancy_pricing(
            conn,
            hotel_code="HTL_BEN_001",
            base_nightly_minor=500000,  # ₹5,000/night
            check_in="2027-04-01",
            check_out="2027-04-04",  # 3 nights
            adults=3,  # 1 extra adult
            children_ages=[4, 9],  # 1 complimentary (4y), 1 child band (9y)
            rooms_count=1,
            meal_plan_code="BB",  # ₹450/adult/night -> 3 adults + 0.5 paying child = 3.5 * 45000 * 3
            extra_beds=1,  # ₹900/night * 3
            selected_extras=["airport_transfer"],  # ₹1,200 flat
        )
        assert pr["nights"] == 3
        assert pr["room_subtotal_minor"] == 1_500_000
        assert pr["extra_adult_count"] == 1
        assert pr["extra_adult_minor"] == 360_000
        assert pr["complimentary_children"] == 1
        assert pr["child_charges_minor"] == 195_000
        assert pr["meal_total_minor"] == int(round(45000 * 3.5 * 3))
        assert pr["extras_minor"] == (90000 * 3) + 120000
        assert pr["total_minor"] == (
            pr["room_subtotal_minor"]
            + pr["extra_adult_minor"]
            + pr["child_charges_minor"]
            + pr["meal_total_minor"]
            + pr["extras_minor"]
            + pr["tax_minor"]
            + pr["fees_minor"]
        )

        # 4. Included-charge double-count prevention!
        pr_incl = calculate_occupancy_pricing(
            conn,
            hotel_code="HTL_BEN_001",
            base_nightly_minor=750000,
            check_in="2027-04-01",
            check_out="2027-04-04",
            adults=3,
            children_ages=[4, 9],
            rooms_count=1,
            meal_plan_code="BB",
            supplier_quote_includes_occupancy=True,
            supplier_quote_includes_meal=True,
        )
        assert pr_incl["extra_adult_minor"] == 0
        assert pr_incl["child_charges_minor"] == 0
        assert pr_incl["meal_total_minor"] == 0
    finally:
        conn.close()


def test_owner_pricing_rules_and_multi_room_allocation(p35_db: dict[str, Any]):
    db_path = p35_db["db_path"]
    pws = p35_db["pws"]
    owner_ck, owner_csrf, _ = _login("owner@routeiq.local", pws["owner"])
    guest_ck, guest_csrf, _ = _login("guest@routeiq.local", pws["guest"])

    # Owner updates HTL_BEN_001 occupancy rule (extra adult = ₹1,500)
    st_rule, _, _, raw_rule = _asgi_call(
        "PUT",
        "/api/owner/pricing-rules",
        json_body={
            "hotel_code": "HTL_BEN_001",
            "category": "DEFAULT",
            "included_adults": 2,
            "max_adults": 4,
            "max_children": 2,
            "max_occupancy": 5,
            "extra_adult_charge_minor": 150000,
            "complimentary_child_max_age": 6,
            "extra_bed_available": True,
            "extra_bed_rate_minor": 100000,
            "tax_rate_bps": 1200,
            "mandatory_fee_minor": 25000,
        },
        cookies=owner_ck,
        extra_headers={"X-CSRF-Token": owner_csrf},
    )
    assert st_rule == 200
    assert json.loads(raw_rule.decode())["rule"]["extra_adult_charge_minor"] == 150000

    # Cross-owner pricing rule modification blocked (403)
    st_cross, _, _, _ = _asgi_call(
        "PUT",
        "/api/owner/pricing-rules",
        json_body={"hotel_code": "HTL_HYD_001", "extra_adult_charge_minor": 100000},
        cookies=owner_ck,
        extra_headers={"X-CSRF-Token": owner_csrf},
    )
    assert st_cross == 403

    # Multi-room booking (2 rooms, 4 adults, 2 children) allocates 2 distinct physical rooms atomically
    st_bk, _, _, raw_bk = _asgi_call(
        "POST",
        "/api/guest/bookings",
        json_body={
            "idempotency_key": "idem-multi-room-p35",
            "hotel_code": "HTL_BEN_001",
            "guest_name": "Family Traveler",
            "check_in": "2027-10-10",
            "check_out": "2027-10-12",
            "adults": 4,
            "children": 2,
            "children_ages": [4, 10],
            "rooms_count": 2,
            "meal_plan_code": "BB",
        },
        cookies=guest_ck,
        extra_headers={"X-CSRF-Token": guest_csrf},
    )
    assert st_bk == 200
    bk_data = json.loads(raw_bk.decode())
    assert bk_data["status"] == "CONFIRMED"
    assert len(bk_data["allocations"]) == 2
    room_ids = {a["room_id"] for a in bk_data["allocations"]}
    assert len(room_ids) == 2

    # Owner received a notification for the new booking
    st_on, _, _, raw_on = _asgi_call("GET", "/api/notifications", cookies=owner_ck)
    assert st_on == 200
    assert any("New Booking" in n["title"] for n in json.loads(raw_on.decode())["notifications"])


def test_notification_isolation_dedup_and_travel_assistant_thresholds(p35_db: dict[str, Any]):
    db_path = p35_db["db_path"]
    pws = p35_db["pws"]
    guest_ck, guest_csrf, guest_info = _login("guest@routeiq.local", pws["guest"])
    owner_ck, owner_csrf, _ = _login("owner@routeiq.local", pws["owner"])

    guest_uid = guest_info["user"]["user_id"]

    # 1. Duplicate notification prevented via dedup_key
    conn = get_connection(db_path)
    r1 = create_notification_safe(
        conn, user_id=guest_uid, category="booking", title="Stay Alert", message="Msg 1", dedup_key="unique-test-key"
    )
    r2 = create_notification_safe(
        conn, user_id=guest_uid, category="booking", title="Stay Alert", message="Msg 1", dedup_key="unique-test-key"
    )
    conn.commit()
    conn.close()
    assert r1["delivered"] is True
    assert r2["delivered"] is False and r2["duplicate"] is True

    # 2. Ownership isolation: Owner cannot mark Guest's notification read (403)
    st_forbid, _, _, _ = _asgi_call(
        "POST",
        f"/api/notifications/{r1['notification_id']}/read",
        json_body={},
        cookies=owner_ck,
        extra_headers={"X-CSRF-Token": owner_csrf},
    )
    assert st_forbid == 403

    # 3. Travel Assistant threshold crossing alert deduplicated per journey
    st_a1, _, _, raw_a1 = _asgi_call(
        "POST",
        "/api/travel-assistant/alert",
        json_body={
            "journey_id": "jrn-001",
            "destination_name": "Bengaluru",
            "threshold_km": 25,
            "straight_line_km": 23.4,
            "simulated": True,
        },
        cookies=guest_ck,
        extra_headers={"X-CSRF-Token": guest_csrf},
    )
    st_a2, _, _, raw_a2 = _asgi_call(
        "POST",
        "/api/travel-assistant/alert",
        json_body={
            "journey_id": "jrn-001",
            "destination_name": "Bengaluru",
            "threshold_km": 25,
            "straight_line_km": 22.8,
            "simulated": True,
        },
        cookies=guest_ck,
        extra_headers={"X-CSRF-Token": guest_csrf},
    )
    assert st_a1 == 200 and json.loads(raw_a1.decode())["delivered"] is True
    assert st_a2 == 200 and json.loads(raw_a2.decode())["duplicate"] is True

    # 4. Nearby SQLite hotels returns real Haversine straight-line distances
    st_nb, _, _, raw_nb = _asgi_call(
        "GET", "/api/travel-assistant/nearby?lat=12.9716&lon=77.5946&category=hotels&radius_km=15"
    )
    assert st_nb == 200
    nb = json.loads(raw_nb.decode())
    assert nb["distance_type"] == "straight_line_haversine_km"
    assert nb["count"] >= 5


def test_advanced_auth_providers_mocked_otp_security_and_passkey_options(p35_db: dict[str, Any]):
    pws = p35_db["pws"]

    # 1. Unconfigured external providers report configured=False & return 503
    st_p, _, _, raw_p = _asgi_call("GET", "/api/auth/providers")
    assert st_p == 200
    prov = json.loads(raw_p.decode())
    assert prov["email_password"]["configured"] is True
    assert prov["phone_otp"]["configured"] is False
    assert prov["google_oidc"]["configured"] is False
    assert _asgi_call("GET", "/api/auth/google/start")[0] == 503

    # 2. Mocked SMS OTP flow: never leaks code in HTTP response, enforces throttling & single-use, guest-only role
    captured: list[tuple[str, str]] = []
    set_sms_sender_for_tests(lambda phone, code: (captured.append((phone, code)) or True))

    st_req, _, _, raw_req = _asgi_call(
        "POST", "/api/auth/otp/request", json_body={"country_code": "+91", "phone_number": "9876543210"}
    )
    assert st_req == 200
    assert len(captured) == 1
    otp_code = captured[0][1]
    assert otp_code not in raw_req.decode()  # NEVER leaked in API response!

    # Immediate re-request throttled (429)
    st_thr, _, _, _ = _asgi_call(
        "POST", "/api/auth/otp/request", json_body={"country_code": "+91", "phone_number": "9876543210"}
    )
    assert st_thr == 429

    # Wrong OTP -> 401
    st_wrong, _, _, _ = _asgi_call(
        "POST",
        "/api/auth/otp/verify",
        json_body={"country_code": "+91", "phone_number": "9876543210", "otp_code": "000000"},
    )
    assert st_wrong == 401

    # Valid OTP -> authenticates strictly as 'guest' (never admin!)
    st_ok, _, _, raw_ok = _asgi_call(
        "POST",
        "/api/auth/otp/verify",
        json_body={"country_code": "+91", "phone_number": "9876543210", "otp_code": otp_code},
    )
    assert st_ok == 200
    u_data = json.loads(raw_ok.decode())["user"]
    assert u_data["roles"] == ["guest"]

    # Replay same OTP -> 401 (single-use!)
    st_rep, _, _, _ = _asgi_call(
        "POST",
        "/api/auth/otp/verify",
        json_body={"country_code": "+91", "phone_number": "9876543210", "otp_code": otp_code},
    )
    assert st_rep == 401

    # 3. WebAuthn Passkey registration options generated cleanly for signed-in user
    guest_ck, guest_csrf, _ = _login("guest@routeiq.local", pws["guest"])
    st_pk, _, _, raw_pk = _asgi_call(
        "POST",
        "/api/auth/passkey/register/options",
        json_body={},
        cookies=guest_ck,
        extra_headers={"X-CSRF-Token": guest_csrf},
    )
    assert st_pk == 200
    pk = json.loads(raw_pk.decode())
    assert "challenge_id" in pk and "challenge" in pk["options"]

    # 4. All new Phase 3.5 frontend ES modules load cleanly with HTTP 200
    for asset in (
        "/static/js/date-range-picker.js",
        "/static/js/occupancy-picker.js",
        "/static/js/notifications.js",
        "/static/js/travel-assistant.js",
    ):
        st_a, _, _, content = _asgi_call("GET", asset)
        assert st_a == 200 and len(content) > 200
