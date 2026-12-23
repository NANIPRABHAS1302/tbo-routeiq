"""Phase 3 Web UI, ES modules, scoped role security, and end-to-end integration tests."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from routeiq.api import STATIC_DIR, app
from routeiq.auth import DEFAULT_ROLE_KEYS
from routeiq.metrics import SYNTHETIC_LABEL


def _asgi_call(
    method: str,
    full_path: str,
    *,
    json_body: dict[str, Any] | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    parsed = urlsplit(full_path)
    raw_body = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
    headers: list[tuple[bytes, bytes]] = []
    if json_body is not None:
        headers.append((b"content-type", b"application/json"))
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
    chunks: list[bytes] = []

    async def _run() -> None:
        sent = False
        done_event = asyncio.Event()

        async def receive() -> dict[str, Any]:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": raw_body, "more_body": False}
            await done_event.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                for k, v in message.get("headers", []):
                    resp_headers[k.decode("latin-1").lower()] = v.decode("latin-1")
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                if not message.get("more_body", False):
                    done_event.set()

        await app(scope, receive, send)

    asyncio.run(_run())
    return status_code, resp_headers, b"".join(chunks)


def test_root_html_docs_and_all_es_module_static_assets_load():
    status, headers, body = _asgi_call("GET", "/")
    assert status == 200
    assert "text/html" in headers.get("content-type", "")
    html = body.decode("utf-8")
    assert "TBO RouteIQ" in html
    assert 'type="module" src="/static/app.js"' in html
    assert "SYNTHETIC PROTOTYPE" in html
    assert "Prices and availability from suppliers change constantly" in html

    # OpenAPI /docs must NOT be shadowed
    docs_status, _, docs_body = _asgi_call("GET", "/docs")
    assert docs_status == 200
    assert "Swagger UI" in docs_body.decode("utf-8")

    # Core CSS, JS modules, and offline representative hotel SVG visuals
    for path in (
        "/static/styles.css",
        "/static/app.js",
        "/static/js/api-client.js",
        "/static/js/agent.js",
        "/static/js/admin.js",
        "/static/js/executive.js",
        "/static/js/checkout.js",
        "/static/js/charts.js",
        "/static/img/hotel-exterior.svg",
        "/static/img/hotel-room.svg",
        "/static/img/hotel-spa.svg",
    ):
        st, _, content = _asgi_call("GET", path)
        assert st == 200, f"Expected 200 for {path}, got {st}"
        assert len(content) > 100

    assert "Active Demo Telemetry" in html
    assert "OTA Competitive Gap Analysis" in html
    assert "leaflet" in html.lower()
    agent_js = (STATIC_DIR / "js" / "agent.js").read_text(encoding="utf-8")
    assert "Representative Synthetic Imagery" in agent_js
    assert "RouteIQ Adaptive Router" in agent_js
    exec_js = (STATIC_DIR / "js" / "executive.js").read_text(encoding="utf-8")
    assert "Phase 2 Roadmap" in exec_js

    css_text = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    assert "#080B12" in css_text
    assert "#E11D48" in css_text
    assert "prefers-reduced-motion" in css_text


def test_no_raw_secrets_in_frontend_static_files():
    forbidden = list(DEFAULT_ROLE_KEYS.keys()) + ["primary-key", "secondary-key"]
    static_files = list(STATIC_DIR.rglob("*"))
    checked = 0
    for fpath in static_files:
        if not fpath.is_file():
            continue
        checked += 1
        text = fpath.read_text(encoding="utf-8", errors="ignore")
        for secret in forbidden:
            assert secret not in text, f"Raw secret '{secret}' leaked into {fpath}"
    assert checked >= 9


def test_scoped_role_security_and_admin_config_422():
    # Invalid X-API-Key -> 401
    st_unauth, _, _ = _asgi_call(
        "POST",
        "/api/admin/config",
        json_body={"top_k": 5},
        extra_headers={"X-API-Key": "bogus-key"},
    )
    assert st_unauth == 401

    # B2C role key trying to modify admin config or simulate fault -> 403
    st_forbid_key, _, _ = _asgi_call(
        "POST",
        "/api/admin/config",
        json_body={"top_k": 5},
        extra_headers={"X-API-Key": "riq-b2c-demo-key"},
    )
    assert st_forbid_key == 403

    st_forbid_role, _, _ = _asgi_call(
        "POST",
        "/api/ops/simulate-fault",
        json_body={"fault_type": "normal"},
        extra_headers={"X-RouteIQ-Role": "b2c"},
    )
    assert st_forbid_role == 403

    # Admin role with out-of-range value -> HTTP 422
    st_422, _, _ = _asgi_call(
        "POST",
        "/api/admin/config",
        json_body={"top_k": 99, "epsilon": 0.99},
        extra_headers={"X-API-Key": "riq-admin-demo-key"},
    )
    assert st_422 == 422

    # Admin role with valid config -> HTTP 200
    st_ok, _, body_ok = _asgi_call(
        "POST",
        "/api/admin/config",
        json_body={
            "top_k": 5,
            "epsilon": 0.12,
            "min_margin_pct": 0.08,
            "max_premium_ratio": 1.08,
            "circuit_breaker_threshold": 2,
            "cooldown_steps": 4,
            "cache_ttl_seconds": 120.0,
            "default_strategy": "lgbm_epsilon_greedy",
        },
        extra_headers={"X-API-Key": "riq-admin-demo-key"},
    )
    assert st_ok == 200
    assert json.loads(body_ok.decode("utf-8"))["config"]["top_k"] == 5


def test_end_to_end_hotels_search_book_fault_sim_ops_and_metrics(tmp_path: Path):
    app.state.db_path = tmp_path / "test_routeiq.db"
    try:
        # 1) /api/hotels returns 70 seeded hotels (50 base + 20 India 1★–5★ extended) with state & mandal_locality
        h_status, _, h_body = _asgi_call(
            "GET", "/api/hotels", extra_headers={"X-RouteIQ-Role": "b2c"}
        )
        assert h_status == 200
        h_data = json.loads(h_body.decode("utf-8"))
        assert h_data["data_label"] == SYNTHETIC_LABEL
        assert h_data["count"] == 70
        assert {"Bengaluru", "Dubai", "Goa", "Hyderabad", "Singapore", "Anantapur", "Tirupati", "Warangal", "Mysuru", "Mumbai", "Pune"}.issubset(
            set(h_data["cities"])
        )
        assert {"Andhra Pradesh", "Telangana", "Karnataka", "Goa", "Maharashtra"}.issubset(
            set(h_data["states"])
        )
        stars_present = {h["star_rating"] for h in h_data["hotels"]}
        assert stars_present == {1, 2, 3, 4, 5}
        assert all("state" in h and "mandal_locality" in h for h in h_data["hotels"])

        # Filter by state=Andhra Pradesh
        ap_status, _, ap_body = _asgi_call(
            "GET", "/api/hotels?state=Andhra%20Pradesh", extra_headers={"X-RouteIQ-Role": "b2c"}
        )
        assert ap_status == 200
        ap_data = json.loads(ap_body.decode("utf-8"))
        assert ap_data["count"] == 6
        assert {h["city_name"] for h in ap_data["hotels"]} == {"Anantapur", "Tirupati"}

        # 2) /api/search returns deduplicated city hotel cards + routing trace
        s_status, _, s_body = _asgi_call(
            "POST",
            "/api/search",
            json_body={
                "city": "Bengaluru",
                "check_in": "2027-02-15",
                "check_out": "2027-02-17",
                "adults": 2,
                "rooms": 1,
                "sort_by": "ev",
            },
            extra_headers={"X-RouteIQ-Role": "b2c"},
        )
        assert s_status == 200
        s_data = json.loads(s_body.decode("utf-8"))
        assert s_data["data_label"] == SYNTHETIC_LABEL
        assert len(s_data["hotels"]) == 12
        assert s_data["dedup"]["incompatible_merge_count"] == 0

        top_hotel = s_data["hotels"][0]
        assert top_hotel["compared_suppliers_count"] == len(s_data["routing"]["selected_suppliers"])
        assert top_hotel["tax_inclusive"] is True
        assert len(top_hotel["why_this_offer"]) >= 3

        # 3) /api/book triggers 1-hop failover + surfaces price_delta + records correlation_id
        corr_id = "corr-webui-e2e-02"
        b_status, _, b_body = _asgi_call(
            "POST",
            "/api/book",
            json_body={
                "idempotency_key": "idem-webui-e2e-02",
                "correlation_id": corr_id,
                "offer": top_hotel["best_offer"],
                "expected_sell_price": top_hotel["best_offer"]["sell_price"],
                "simulate_supplier_error": True,
                "backup_offers": top_hotel["backup_offers"],
                "backup_live_prices": {
                    top_hotel["backup_offers"][0]["offer_id"]: round(
                        top_hotel["best_offer"]["sell_price"] + 650.0, 2
                    )
                },
                "agent_price_consent": False,
                "max_failover_hops": 1,
            },
            extra_headers={"X-RouteIQ-Role": "b2c"},
        )
        assert b_status == 200
        b_data = json.loads(b_body.decode("utf-8"))
        assert b_data["status"] == "PRICE_CHANGED_CONFIRM_REQUIRED"
        assert b_data["failover_used"] is True
        assert b_data["price_delta"] == 650.0
        assert b_data["correlation_id"] == corr_id

        # 4) Ops Console event timeline + 16-supplier matrix + controlled fault simulator
        ev_status, _, ev_body = _asgi_call(
            "GET",
            f"/api/ops/events?correlation_id={corr_id}",
            extra_headers={"X-RouteIQ-Role": "admin"},
        )
        assert ev_status == 200
        ev_data = json.loads(ev_body.decode("utf-8"))
        assert ev_data["count"] >= 3
        assert all(ev["correlation_id"] == corr_id for ev in ev_data["events"])
        assert "last_search_trace" in ev_data

        sim_status, _, sim_body = _asgi_call(
            "POST",
            "/api/ops/simulate-fault",
            json_body={"fault_type": "ambiguous_timeout", "supplier_id": "SUP_01"},
            extra_headers={"X-RouteIQ-Role": "admin"},
        )
        assert sim_status == 200
        assert json.loads(sim_body.decode("utf-8"))["status"] == "AMBIGUOUS_CHECK"

        sup_status, _, sup_body = _asgi_call(
            "GET", "/api/ops/suppliers", extra_headers={"X-RouteIQ-Role": "admin"}
        )
        assert sup_status == 200
        sup_data = json.loads(sup_body.decode("utf-8"))
        assert len(sup_data["suppliers"]) == 16
        assert "primary_key" not in json.dumps(sup_data)

        # Reset demo state cleanly
        rst_status, _, _ = _asgi_call(
            "POST",
            "/api/ops/simulate-fault",
            json_body={"fault_type": "reset"},
            extra_headers={"X-RouteIQ-Role": "admin"},
        )
        assert rst_status == 200

        # 5) Executive Hub /api/metrics returns live 30-seed benchmark data
        m_status, _, m_body = _asgi_call(
            "GET", "/api/metrics", extra_headers={"X-RouteIQ-Role": "executive"}
        )
        assert m_status == 200
        m_data = json.loads(m_body.decode("utf-8"))
        assert m_data["status"] == "ready"
        assert m_data["data_label"] == SYNTHETIC_LABEL
        assert "pillars" in m_data
        assert "baselines" in m_data
        assert "supplier_matrix" in m_data
    finally:
        if hasattr(app.state, "db_path"):
            delattr(app.state, "db_path")
