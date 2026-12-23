from pathlib import Path

from routeiq.auth import ResilientSupplierKeyManager, verify_role_key
from routeiq.db import init_db, list_hotels
from routeiq.rate_limiter import SupplierRateLimiter


def test_db_auto_seeds_50_hotels_across_5_cities(tmp_path: Path):
    db_file = tmp_path / "routeiq.db"
    inserted = init_db(db_file)
    assert inserted == 50

    # Idempotent second call does not duplicate rows
    assert init_db(db_file) == 50

    hotels = list_hotels(db_file)
    assert len(hotels) == 50
    cities = {h["city_name"] for h in hotels}
    assert cities == {"Bengaluru", "Hyderabad", "Goa", "Dubai", "Singapore"}

    sample = hotels[0]
    for col in (
        "hotel_code",
        "hotel_name",
        "city_name",
        "star_rating",
        "facilities_json",
        "nearby_attractions",
        "address",
        "lat",
        "lon",
    ):
        assert col in sample
    assert {"food", "spa", "pool"}.issubset(sample["facilities"].keys())


def test_rate_limiter_tracks_live_rpm_quota_and_throttles():
    now = [1000.0]
    limiter = SupplierRateLimiter(
        supplier_ids=[f"SUP_{i + 1:02d}" for i in range(16)],
        default_rpm=3,
        clock=lambda: now[0],
    )
    assert limiter.allow("SUP_01") is True
    assert limiter.allow("SUP_01") is True
    assert limiter.allow("SUP_01") is True
    assert limiter.allow("SUP_01") is False  # throttled

    status = limiter.get_status("SUP_01")
    assert status["live_rpm"] == 3
    assert status["throttle_count"] == 1
    assert status["remaining_quota"] < 1.0

    # Advance 60 seconds -> quota refills
    now[0] += 60.0
    assert limiter.allow("SUP_01") is True
    assert limiter.get_status("SUP_01")["live_rpm"] == 1


def test_auth_role_keys_and_supplier_key_failover():
    assert verify_role_key("riq-b2c-demo-key") == "b2c"
    assert verify_role_key("riq-admin-demo-key", allowed_roles={"admin"}) == "admin"
    assert verify_role_key("riq-b2c-demo-key", allowed_roles={"admin", "executive"}) is None
    assert verify_role_key("invalid-key") is None

    mgr = ResilientSupplierKeyManager({"SUP_01": ("p1", "s1"), "SUP_02": ("p2", "s2")})
    assert mgr.get_active_key("SUP_01") == "p1"
    assert mgr.report_http_status("SUP_01", 429) is True
    assert mgr.get_active_key("SUP_01") == "s1"
    assert mgr.get_state("SUP_01")["failover_count"] == 1

    assert mgr.get_active_key("SUP_02") == "p2"
    assert mgr.report_http_status("SUP_02", 401) is True
    assert mgr.get_active_key("SUP_02") == "s2"
    assert mgr.report_http_status("SUP_02", 401) is False  # already on secondary
