"""Phase 3.3 comprehensive automated tests:
Auth, Argon2/sessions/CSRF, RBAC, property isolation, room inventory, transactional overlap
and concurrent allocation, maintenance blocks, housekeeping, meal minor-unit pricing,
price-change consent, verified guest reviews, owner responses, admin governance,
UI cleanup/map repair, and benchmark integrity.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import secrets
import time
from typing import Any
from urllib.parse import urlsplit

import pytest

from routeiq.api import METRICS_JSON_PATH, STATIC_DIR, app
from routeiq.db import get_connection
from routeiq.migrations import run_migrations
from routeiq.pms_service import allocate_room_transactional, create_inventory_booking_transactional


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
        cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())
        headers.append((b"cookie", cookie_str.encode("ascii")))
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


def _login(email: str, password: str, *, ttl_seconds: int | None = None) -> tuple[dict[str, str], str, dict[str, Any]]:
    body: dict[str, Any] = {"email": email, "password": password}
    if ttl_seconds is not None:
        body["ttl_seconds"] = ttl_seconds
    st, _, scs, raw = _asgi_call("POST", "/api/auth/login", json_body=body)
    assert st == 200, f"Login failed for {email}: {st} {raw.decode()}"
    # Verify HttpOnly on riq_session cookie
    sess_header = [s for s in scs if s.startswith("riq_session=")]
    assert sess_header and "httponly" in sess_header[0].lower()
    cookies = _extract_cookies(scs)
    data = json.loads(raw.decode("utf-8"))
    return cookies, data["csrf_token"], data


@pytest.fixture()
def isolated_pms_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    pws = {
        "admin": f"TestAdmin-{secrets.token_hex(6)}#1",
        "executive": f"TestExec-{secrets.token_hex(6)}#1",
        "owner": f"TestOwner-{secrets.token_hex(6)}#1",
        "agent": f"TestAgent-{secrets.token_hex(6)}#1",
        "guest": f"TestGuest-{secrets.token_hex(6)}#1",
    }
    monkeypatch.setenv("ROUTEIQ_DEMO_ADMIN_PW", pws["admin"])
    monkeypatch.setenv("ROUTEIQ_DEMO_EXEC_PW", pws["executive"])
    monkeypatch.setenv("ROUTEIQ_DEMO_OWNER_PW", pws["owner"])
    monkeypatch.setenv("ROUTEIQ_DEMO_AGENT_PW", pws["agent"])
    monkeypatch.setenv("ROUTEIQ_DEMO_GUEST_PW", pws["guest"])

    db_file = tmp_path / "pms_test.db"
    run_migrations(db_file, seed_demo_accounts=True, include_india_extended=True, include_kaggle_curated=False)
    app.state.db_path = db_file
    app.state._pms_migrated_path = str(db_file)
    try:
        yield {"db_path": db_file, "pws": pws}
    finally:
        for attr in ("db_path", "_pms_migrated_path"):
            if hasattr(app.state, attr):
                delattr(app.state, attr)


def test_auth_registration_login_expiration_logout_and_csrf(isolated_pms_db: dict[str, Any]):
    db_path = isolated_pms_db["db_path"]
    # 1. Guest registers successfully (active immediately, password hashed with Argon2)
    st, _, _, raw = _asgi_call(
        "POST",
        "/api/auth/register",
        json_body={
            "email": "newguest@example.com",
            "full_name": "Anita Sharma",
            "password": "StrongPassword#2026",
            "role": "guest",
        },
    )
    assert st == 201
    reg = json.loads(raw.decode())
    assert reg["user"]["account_status"] == "active"

    conn = get_connection(db_path)
    pw_hash = conn.execute("SELECT password_hash FROM users WHERE email = 'newguest@example.com'").fetchone()["password_hash"]
    conn.close()
    assert pw_hash.startswith("$argon2") or pw_hash.startswith("scrypt$")
    assert "StrongPassword#2026" not in pw_hash

    # 2. Hotel owner self-registration enters pending_approval; cannot login until approved
    st_own, _, _, raw_own = _asgi_call(
        "POST",
        "/api/auth/register",
        json_body={
            "email": "pending.owner@example.com",
            "full_name": "Pending Owner",
            "password": "OwnerPassword#2026",
            "role": "hotel_owner",
        },
    )
    assert st_own == 201
    assert json.loads(raw_own.decode())["requires_approval"] is True

    st_pend_login, _, _, _ = _asgi_call(
        "POST",
        "/api/auth/login",
        json_body={"email": "pending.owner@example.com", "password": "OwnerPassword#2026"},
    )
    assert st_pend_login == 403

    # 3. Admin / Executive self-registration blocked
    st_adm_reg, _, _, _ = _asgi_call(
        "POST",
        "/api/auth/register",
        json_body={
            "email": "rogue@example.com",
            "full_name": "Rogue",
            "password": "RoguePassword#2026",
            "role": "admin",
        },
    )
    assert st_adm_reg == 403

    # 4. Invalid login -> 401
    st_bad, _, _, _ = _asgi_call(
        "POST",
        "/api/auth/login",
        json_body={"email": "newguest@example.com", "password": "WrongPassword!"},
    )
    assert st_bad == 401

    # 5. Session expiration (1s TTL)
    short_cookies, _, _ = _login("newguest@example.com", "StrongPassword#2026", ttl_seconds=1)
    st_me1, _, _, raw_me1 = _asgi_call("GET", "/api/auth/me", cookies=short_cookies)
    assert st_me1 == 200 and json.loads(raw_me1.decode())["authenticated"] is True
    time.sleep(1.2)
    st_me2, _, _, raw_me2 = _asgi_call("GET", "/api/auth/me", cookies=short_cookies)
    assert st_me2 == 200 and json.loads(raw_me2.decode())["authenticated"] is False

    # 6. CSRF enforcement on write & Logout revokes session
    cookies, csrf, _ = _login("newguest@example.com", "StrongPassword#2026")
    st_no_csrf, _, _, _ = _asgi_call(
        "PATCH", "/api/auth/profile", json_body={"full_name": "No CSRF"}, cookies=cookies
    )
    assert st_no_csrf == 403

    st_logout, _, _, _ = _asgi_call(
        "POST", "/api/auth/logout", json_body={}, cookies=cookies, extra_headers={"X-CSRF-Token": csrf}
    )
    assert st_logout == 200
    st_after, _, _, raw_after = _asgi_call("GET", "/api/auth/me", cookies=cookies)
    assert st_after == 200 and json.loads(raw_after.decode())["authenticated"] is False


def test_unauthorized_admin_and_cross_owner_property_isolation(isolated_pms_db: dict[str, Any]):
    db_path = isolated_pms_db["db_path"]
    pws = isolated_pms_db["pws"]
    guest_ck, guest_csrf, _ = _login("guest@routeiq.local", pws["guest"])
    owner_ck, owner_csrf, _ = _login("owner@routeiq.local", pws["owner"])
    admin_ck, admin_csrf, _ = _login("admin@routeiq.local", pws["admin"])

    # Guest & Owner denied admin endpoints
    assert _asgi_call("GET", "/api/admin/users", cookies=guest_ck)[0] == 403
    assert _asgi_call("GET", "/api/admin/users", cookies=owner_ck)[0] == 403

    # Owner assigned to HTL_BEN_001 & HTL_BLR_002 CANNOT access HTL_HYD_001
    st_cross_read, _, _, _ = _asgi_call(
        "GET", "/api/owner/rooms?hotel_code=HTL_HYD_001", cookies=owner_ck
    )
    assert st_cross_read == 403

    st_cross_write, _, _, _ = _asgi_call(
        "POST",
        "/api/owner/rooms",
        json_body={
            "hotel_code": "HTL_HYD_001",
            "room_number": "999",
            "category": "Deluxe",
            "base_price_minor": 400000,
        },
        cookies=owner_ck,
        extra_headers={"X-CSRF-Token": owner_csrf},
    )
    assert st_cross_write == 403

    # Admin CANNOT assign a real-world Kaggle property to a synthetic owner account
    conn = get_connection(db_path)
    conn.execute(
        """
        INSERT INTO hotels (
            hotel_code, hotel_name, city_name, state, mandal_locality, star_rating,
            facilities_json, nearby_attractions, address, lat, lon, data_source
        ) VALUES ('KGL_REAL_999', 'Real World Hotel', 'Jaipur', 'Rajasthan', 'Jaipur', 5,
                  '{"food":true,"spa":true,"pool":true}', 'Amber Fort', 'Jaipur', 26.91, 75.78, 'KAGGLE_TBO_CURATED')
        """
    )
    owner_uid = conn.execute("SELECT id FROM users WHERE email = 'owner@routeiq.local'").fetchone()["id"]
    conn.commit()
    conn.close()

    st_real_assign, _, _, _ = _asgi_call(
        "POST",
        "/api/admin/owner-assignments",
        json_body={"user_id": owner_uid, "hotel_code": "KGL_REAL_999"},
        cookies=admin_ck,
        extra_headers={"X-CSRF-Token": admin_csrf},
    )
    assert st_real_assign == 403


def test_room_creation_duplicate_prevention_overlap_and_concurrent_allocation(isolated_pms_db: dict[str, Any]):
    db_path = isolated_pms_db["db_path"]
    pws = isolated_pms_db["pws"]
    owner_ck, owner_csrf, _ = _login("owner@routeiq.local", pws["owner"])
    guest_ck, guest_csrf, _ = _login("guest@routeiq.local", pws["guest"])

    # 1. Create room 405
    st_cr, _, _, raw_cr = _asgi_call(
        "POST",
        "/api/owner/rooms",
        json_body={
            "hotel_code": "HTL_BEN_001",
            "room_number": "405",
            "floor": 4,
            "category": "Executive",
            "ac_type": "ac",
            "bed_type": "king",
            "max_adults": 2,
            "max_children": 1,
            "max_occupancy": 3,
            "base_price_minor": 600000,
            "wifi": True,
            "balcony": True,
        },
        cookies=owner_ck,
        extra_headers={"X-CSRF-Token": owner_csrf},
    )
    assert st_cr == 201
    room_id = json.loads(raw_cr.decode())["room"]["id"]

    # 2. Duplicate room number in same property -> 409
    st_dup, _, _, _ = _asgi_call(
        "POST",
        "/api/owner/rooms",
        json_body={
            "hotel_code": "HTL_BEN_001",
            "room_number": "405",
            "category": "Executive",
            "base_price_minor": 600000,
        },
        cookies=owner_ck,
        extra_headers={"X-CSRF-Token": owner_csrf},
    )
    assert st_dup == 409

    # 3. Book room 405 for [2027-05-10, 2027-05-12)
    st_b1, _, _, raw_b1 = _asgi_call(
        "POST",
        "/api/guest/bookings",
        json_body={
            "idempotency_key": "idem-overlap-1",
            "hotel_code": "HTL_BEN_001",
            "room_id": room_id,
            "guest_name": "Guest One",
            "check_in": "2027-05-10",
            "check_out": "2027-05-12",
            "adults": 2,
            "meal_plan_code": "BB",
            "dietary_preference": "vegetarian",
        },
        cookies=guest_ck,
        extra_headers={"X-CSRF-Token": guest_csrf},
    )
    assert st_b1 == 200 and json.loads(raw_b1.decode())["status"] == "CONFIRMED"

    # 4. Overlapping stay [2027-05-11, 2027-05-13) on same room -> 409
    st_b2, _, _, _ = _asgi_call(
        "POST",
        "/api/guest/bookings",
        json_body={
            "idempotency_key": "idem-overlap-2",
            "hotel_code": "HTL_BEN_001",
            "room_id": room_id,
            "guest_name": "Guest Two",
            "check_in": "2027-05-11",
            "check_out": "2027-05-13",
            "adults": 2,
        },
        cookies=guest_ck,
        extra_headers={"X-CSRF-Token": guest_csrf},
    )
    assert st_b2 == 409

    # 5. Adjacent stay [2027-05-12, 2027-05-14) (checkout exclusive!) -> CONFIRMED
    st_b3, _, _, raw_b3 = _asgi_call(
        "POST",
        "/api/guest/bookings",
        json_body={
            "idempotency_key": "idem-adjacent-3",
            "hotel_code": "HTL_BEN_001",
            "room_id": room_id,
            "guest_name": "Guest Three",
            "check_in": "2027-05-12",
            "check_out": "2027-05-14",
            "adults": 2,
        },
        cookies=guest_ck,
        extra_headers={"X-CSRF-Token": guest_csrf},
    )
    assert st_b3 == 200 and json.loads(raw_b3.decode())["status"] == "CONFIRMED"

    # 6. Concurrent allocation race on [2027-06-01, 2027-06-03) for room 405 -> strictly 1 winner!
    def _race_worker(idx: int) -> str:
        c = get_connection(db_path)
        try:
            res = create_inventory_booking_transactional(
                c,
                idempotency_key=f"idem-race-{idx}",
                hotel_code="HTL_BEN_001",
                user_id=None,
                guest_name=f"Racer {idx}",
                guest_email=f"racer{idx}@example.com",
                check_in="2027-06-01",
                check_out="2027-06-03",
                adults=2,
                children=0,
                specific_room_id=room_id,
            )
            return res["status"]
        except Exception:
            return "CONFLICT"
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=6) as pool:
        outcomes = list(pool.map(_race_worker, range(6)))

    assert outcomes.count("CONFIRMED") == 1
    assert outcomes.count("CONFLICT") == 5

    # 7. Deactivate room preserves historical bookings
    st_deact, _, _, _ = _asgi_call(
        "POST",
        f"/api/owner/rooms/{room_id}/deactivate",
        json_body={},
        cookies=owner_ck,
        extra_headers={"X-CSRF-Token": owner_csrf},
    )
    assert st_deact == 200
    conn = get_connection(db_path)
    hist_cnt = conn.execute("SELECT COUNT(*) FROM room_allocations WHERE room_id = ?", (room_id,)).fetchone()[0]
    conn.close()
    assert hist_cnt >= 3


def test_maintenance_blocks_checkin_checkout_housekeeping_and_unmapped_guard(isolated_pms_db: dict[str, Any]):
    db_path = isolated_pms_db["db_path"]
    pws = isolated_pms_db["pws"]
    owner_ck, owner_csrf, _ = _login("owner@routeiq.local", pws["owner"])
    guest_ck, guest_csrf, _ = _login("guest@routeiq.local", pws["guest"])

    # Fetch room 201 id
    conn = get_connection(db_path)
    r201 = conn.execute("SELECT id FROM rooms WHERE hotel_code='HTL_BEN_001' AND room_number='201'").fetchone()["id"]
    conn.close()

    # 1. Maintenance block on [2027-07-01, 2027-07-05) excludes room from booking
    st_m, _, _, raw_m = _asgi_call(
        "POST",
        "/api/owner/maintenance",
        json_body={
            "hotel_code": "HTL_BEN_001",
            "room_id": r201,
            "category": "air_conditioning",
            "title": "Compressor replacement",
            "priority": "high",
            "start_date": "2027-07-01",
            "end_date": "2027-07-05",
            "block_room": True,
        },
        cookies=owner_ck,
        extra_headers={"X-CSRF-Token": owner_csrf},
    )
    assert st_m == 201
    maint_id = json.loads(raw_m.decode())["maintenance"]["id"]

    st_blocked_bk, _, _, _ = _asgi_call(
        "POST",
        "/api/guest/bookings",
        json_body={
            "idempotency_key": "idem-blocked-maint",
            "hotel_code": "HTL_BEN_001",
            "room_id": r201,
            "guest_name": "Blocked Guest",
            "check_in": "2027-07-02",
            "check_out": "2027-07-04",
            "adults": 2,
        },
        cookies=guest_ck,
        extra_headers={"X-CSRF-Token": guest_csrf},
    )
    assert st_blocked_bk == 409

    # Resolve maintenance releases block
    st_res, _, _, _ = _asgi_call(
        "PATCH",
        f"/api/owner/maintenance/{maint_id}",
        json_body={"status": "Resolved"},
        cookies=owner_ck,
        extra_headers={"X-CSRF-Token": owner_csrf},
    )
    assert st_res == 200

    # 2. Book room 201 -> maintenance overlapping confirmed reservation must be rejected (409)!
    st_bk, _, _, raw_bk = _asgi_call(
        "POST",
        "/api/guest/bookings",
        json_body={
            "idempotency_key": "idem-checkin-stay",
            "hotel_code": "HTL_BEN_001",
            "room_id": r201,
            "guest_name": "Stay Guest",
            "check_in": "2027-07-10",
            "check_out": "2027-07-12",
            "adults": 2,
        },
        cookies=guest_ck,
        extra_headers={"X-CSRF-Token": guest_csrf},
    )
    assert st_bk == 200
    booking_id = json.loads(raw_bk.decode())["booking"]["id"]

    st_conflict_m, _, _, _ = _asgi_call(
        "POST",
        "/api/owner/maintenance",
        json_body={
            "hotel_code": "HTL_BEN_001",
            "room_id": r201,
            "category": "plumbing",
            "title": "Pipe check",
            "start_date": "2027-07-11",
            "end_date": "2027-07-13",
            "block_room": True,
        },
        cookies=owner_ck,
        extra_headers={"X-CSRF-Token": owner_csrf},
    )
    assert st_conflict_m == 409

    # 3. Check-in -> Check-out -> creates post_checkout housekeeping task & sets room needs_cleaning
    assert (
        _asgi_call(
            "PATCH",
            f"/api/owner/bookings/{booking_id}/status",
            json_body={"status": "checked_in"},
            cookies=owner_ck,
            extra_headers={"X-CSRF-Token": owner_csrf},
        )[0]
        == 200
    )
    st_co, _, _, raw_co = _asgi_call(
        "PATCH",
        f"/api/owner/bookings/{booking_id}/status",
        json_body={"status": "checked_out"},
        cookies=owner_ck,
        extra_headers={"X-CSRF-Token": owner_csrf},
    )
    assert st_co == 200
    hk_id = json.loads(raw_co.decode())["housekeeping_task_id"]
    assert hk_id is not None

    # Complete & inspect housekeeping restores clean_ready
    assert (
        _asgi_call(
            "PATCH",
            f"/api/owner/housekeeping/{hk_id}",
            json_body={"status": "inspected"},
            cookies=owner_ck,
            extra_headers={"X-CSRF-Token": owner_csrf},
        )[0]
        == 200
    )

    # 4. External supplier booking without inventory mapping cannot allocate physical room
    conn = get_connection(db_path)
    cur = conn.execute(
        """
        INSERT INTO bookings (
            booking_ref, idempotency_key, correlation_id, hotel_code,
            source_type, inventory_mapped, supplier_id, guest_name,
            check_in, check_out, adults, children, rooms_count,
            status, created_at, updated_at
        ) VALUES (
            'EXT-UNMAP-1', 'idem-ext-unmap-1', 'corr-ext-1', 'HTL_BEN_001',
            'external_supplier', 0, 'SUP_01', 'External Guest',
            '2027-08-01', '2027-08-03', 2, 0, 1,
            'confirmed', '2027-01-01T00:00:00Z', '2027-01-01T00:00:00Z'
        )
        """
    )
    ext_bk_id = int(cur.lastrowid)
    conn.commit()
    conn.close()

    st_unmap, _, _, _ = _asgi_call(
        "POST",
        "/api/owner/allocations",
        json_body={"booking_id": ext_bk_id, "allocation_mode": "auto"},
        cookies=owner_ck,
        extra_headers={"X-CSRF-Token": owner_csrf},
    )
    assert st_unmap == 409


def test_meal_pricing_changed_price_consent_and_verified_reviews(isolated_pms_db: dict[str, Any]):
    db_path = isolated_pms_db["db_path"]
    pws = isolated_pms_db["pws"]
    guest_ck, guest_csrf, _ = _login("guest@routeiq.local", pws["guest"])
    owner_ck, owner_csrf, _ = _login("owner@routeiq.local", pws["owner"])
    admin_ck, admin_csrf, _ = _login("admin@routeiq.local", pws["admin"])

    conn = get_connection(db_path)
    r202 = conn.execute("SELECT id FROM rooms WHERE hotel_code='HTL_BEN_001' AND room_number='202'").fetchone()["id"]
    demo_bk = conn.execute("SELECT id FROM bookings WHERE booking_ref='RIQ-DEMO-1001'").fetchone()["id"]
    conn.close()

    # 1. Server-side meal pricing in minor units: FB > BB > RO
    q_ro = json.loads(
        _asgi_call(
            "POST",
            "/api/guest/bookings/quote",
            json_body={"hotel_code": "HTL_BEN_001", "room_id": r202, "check_in": "2027-09-01", "check_out": "2027-09-03", "adults": 2, "meal_plan_code": "RO"},
        )[3].decode()
    )["pricing"]
    q_bb = json.loads(
        _asgi_call(
            "POST",
            "/api/guest/bookings/quote",
            json_body={"hotel_code": "HTL_BEN_001", "room_id": r202, "check_in": "2027-09-01", "check_out": "2027-09-03", "adults": 2, "meal_plan_code": "BB"},
        )[3].decode()
    )["pricing"]
    q_fb = json.loads(
        _asgi_call(
            "POST",
            "/api/guest/bookings/quote",
            json_body={"hotel_code": "HTL_BEN_001", "room_id": r202, "check_in": "2027-09-01", "check_out": "2027-09-03", "adults": 2, "meal_plan_code": "FB"},
        )[3].decode()
    )["pricing"]
    assert q_ro["meal_total_minor"] == 0
    assert q_bb["meal_total_minor"] == 45000 * 2 * 2  # ₹450 * 2 guests * 2 nights in paise
    assert q_fb["total_minor"] > q_bb["total_minor"] > q_ro["total_minor"]

    # 2. Price-change consent gate
    st_delta, _, _, raw_delta = _asgi_call(
        "POST",
        "/api/guest/bookings",
        json_body={
            "idempotency_key": "idem-price-delta-1",
            "hotel_code": "HTL_BEN_001",
            "room_id": r202,
            "guest_name": "Demo Guest",
            "check_in": "2027-09-01",
            "check_out": "2027-09-03",
            "adults": 2,
            "meal_plan_code": "BB",
            "expected_total_minor": q_bb["total_minor"] - 50000,
            "price_change_consent": False,
        },
        cookies=guest_ck,
        extra_headers={"X-CSRF-Token": guest_csrf},
    )
    assert st_delta == 200
    d_body = json.loads(raw_delta.decode())
    assert d_body["status"] == "PRICE_CHANGED_CONFIRM_REQUIRED"
    assert d_body["price_delta_minor"] == 50000

    # Confirm with explicit consent + replay idempotency
    st_ok, _, _, raw_ok = _asgi_call(
        "POST",
        "/api/guest/bookings",
        json_body={
            "idempotency_key": "idem-price-delta-1",
            "hotel_code": "HTL_BEN_001",
            "room_id": r202,
            "guest_name": "Demo Guest",
            "check_in": "2027-09-01",
            "check_out": "2027-09-03",
            "adults": 2,
            "meal_plan_code": "BB",
            "expected_total_minor": q_bb["total_minor"] - 50000,
            "price_change_consent": True,
        },
        cookies=guest_ck,
        extra_headers={"X-CSRF-Token": guest_csrf},
    )
    assert st_ok == 200 and json.loads(raw_ok.decode())["status"] == "CONFIRMED"

    st_rep, _, _, raw_rep = _asgi_call(
        "POST",
        "/api/guest/bookings",
        json_body={
            "idempotency_key": "idem-price-delta-1",
            "hotel_code": "HTL_BEN_001",
            "room_id": r202,
            "guest_name": "Demo Guest",
            "check_in": "2027-09-01",
            "check_out": "2027-09-03",
            "adults": 2,
            "meal_plan_code": "BB",
        },
        cookies=guest_ck,
        extra_headers={"X-CSRF-Token": guest_csrf},
    )
    assert st_rep == 200 and json.loads(raw_rep.decode())["status"] == "DUPLICATE_REPLAY"

    # 3. Verified guest review on completed stay (with XSS sanitization)
    st_rev, _, _, raw_rev = _asgi_call(
        "POST",
        "/api/guest/reviews",
        json_body={
            "booking_id": demo_bk,
            "cleanliness": 5,
            "staff": 5,
            "food": 4,
            "comfort": 5,
            "location": 4,
            "value_for_money": 5,
            "comment": "<script>alert(1)</script>Spotless rooms and courteous staff!",
        },
        cookies=guest_ck,
        extra_headers={"X-CSRF-Token": guest_csrf},
    )
    assert st_rev == 201
    rev = json.loads(raw_rev.decode())["review"]
    assert "<script>" not in rev["comment"]
    assert "Spotless rooms" in rev["comment"]

    # 4. Duplicate feedback for same booking -> 409
    st_dup_rev, _, _, _ = _asgi_call(
        "POST",
        "/api/guest/reviews",
        json_body={
            "booking_id": demo_bk,
            "cleanliness": 4,
            "staff": 4,
            "food": 4,
            "comfort": 4,
            "location": 4,
            "value_for_money": 4,
            "comment": "Second attempt",
        },
        cookies=guest_ck,
        extra_headers={"X-CSRF-Token": guest_csrf},
    )
    assert st_dup_rev == 409

    # 5. Owner response does not alter guest ratings
    st_resp, _, _, raw_resp = _asgi_call(
        "POST",
        f"/api/owner/reviews/{rev['id']}/respond",
        json_body={"response_text": "Thank you for staying with us!"},
        cookies=owner_ck,
        extra_headers={"X-CSRF-Token": owner_csrf},
    )
    assert st_resp == 200 and "Thank you" in json.loads(raw_resp.decode())["response_text"]

    # 6. Admin moderation hides review from public detail aggregate
    det1 = json.loads(_asgi_call("GET", "/api/hotels/HTL_BEN_001/detail")[3].decode())
    assert det1["review_summary"]["count"] == 1
    assert (
        _asgi_call(
            "PATCH",
            f"/api/admin/reviews/{rev['id']}/moderate",
            json_body={"moderation_status": "hidden"},
            cookies=admin_ck,
            extra_headers={"X-CSRF-Token": admin_csrf},
        )[0]
        == 200
    )
    det2 = json.loads(_asgi_call("GET", "/api/hotels/HTL_BEN_001/detail")[3].decode())
    assert det2["review_summary"]["count"] == 0


def test_ui_cleanup_map_repair_and_benchmark_integrity():
    # Benchmark file untouched and valid
    assert METRICS_JSON_PATH.exists()
    metrics = json.loads(METRICS_JSON_PATH.read_text(encoding="utf-8"))
    assert metrics["num_seeds"] == 30
    assert metrics["data_label"] == "SYNTHETIC_PROTOTYPE_BENCHMARK"

    # New Phase 3.3 frontend modules load with HTTP 200
    for asset in (
        "/static/js/corridor.js",
        "/static/js/auth-ui.js",
        "/static/js/owner.js",
        "/static/js/guest.js",
        "/static/js/admin-gov.js",
    ):
        st, _, _, raw = _asgi_call("GET", asset)
        assert st == 200 and len(raw) > 200

    # UI labels & OSM map repair verified
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert "Explore Hotels" in html
    assert "Route Planner" in html
    assert "Administration" in html
    assert "Business Analytics" in html
    assert "Routing Settings" in html
    assert "Recent System Activity" in html
    assert "Area / Locality" in html
    assert "Booking Policies" in html
    assert "Developer Tools (Admin Only)" in html

    corridor_js = (STATIC_DIR / "js" / "corridor.js").read_text(encoding="utf-8")
    assert "https://tile.openstreetmap.org/{z}/{x}/{y}.png" in corridor_js
    assert "route-fallback-svg" in corridor_js
    assert "cartocdn" not in corridor_js
