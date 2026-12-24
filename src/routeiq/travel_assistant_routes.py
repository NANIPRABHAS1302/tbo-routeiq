"""RouteIQ Travel Assistant & Nearby Recommendations API (Milestones 3.5E).

- Integrates with user's confirmed bookings and Route Planner destination coordinates.
- Uses Haversine straight-line distance (never mislabeled as road distance or driving time).
- Deduplicates threshold alerts (50, 25, 10, 5, 1 km) per journey; never stores continuous GPS tracks.
- Nearby hotels come strictly from SQLite; nearby POIs (veg/non-veg restaurants, attractions,
  fuel, EV charging, railway, airports) query OpenStreetMap Overpass API with strict attribution
  and graceful offline/unavailable state (never invents names, coordinates, ratings, or distances).
"""

from __future__ import annotations

import json
import time
from typing import Any, Literal
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request as UrlRequest, urlopen

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from routeiq.auth_routes import ensure_pms_db, get_optional_session_user, require_session_user
from routeiq.corridor import KNOWN_CITY_COORDS, haversine_km
from routeiq.db import get_connection
from routeiq.pms_service import create_notification_safe

router = APIRouter(prefix="/api/travel-assistant", tags=["travel-assistant"])

DEFAULT_THRESHOLDS_KM: tuple[int, ...] = (50, 25, 10, 5, 1)

# Brief in-memory Overpass cache (key -> (ts, items)) to respect OSM Overpass usage conditions
_OVERPASS_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_CACHE_TTL_S = 180.0

OVERPASS_CATEGORY_FILTERS: dict[str, str] = {
    "veg_restaurants": 'node["amenity"="restaurant"]["diet:vegetarian"~"yes|only"]',
    "nonveg_restaurants": 'node["amenity"="restaurant"]["diet:vegetarian"!="only"]',
    "attractions": 'node["tourism"~"attraction|museum|viewpoint|monument"]',
    "fuel": 'node["amenity"="fuel"]',
    "ev_charging": 'node["amenity"="charging_station"]',
    "railway": 'node["railway"="station"]',
    "airport": 'node["aeroway"="aerodrome"]',
}


@router.get("/destinations")
def get_travel_destinations(
    request: Request,
    user: dict[str, Any] | None = Depends(get_optional_session_user),
) -> dict[str, Any]:
    """Return confirmed booking destinations for the signed-in user + preset corridor hubs."""
    db_path = ensure_pms_db(request)
    booking_dests: list[dict[str, Any]] = []
    if user is not None:
        conn = get_connection(db_path)
        try:
            rows = conn.execute(
                """
                SELECT b.id AS booking_id, b.booking_ref, b.hotel_code, b.check_in, b.check_out, b.status,
                       h.hotel_name, h.city_name, h.state, h.address, h.lat, h.lon
                FROM bookings b
                JOIN hotels h ON h.hotel_code = b.hotel_code
                WHERE b.user_id = ? AND b.status IN ('confirmed', 'checked_in')
                ORDER BY b.check_in ASC
                """,
                (int(user["user_id"]),),
            ).fetchall()
            booking_dests = [dict(r) for r in rows]
        finally:
            conn.close()

    presets = [
        {"label": name, "lat": lat, "lon": lon}
        for key, (lat, lon, name) in sorted(KNOWN_CITY_COORDS.items())
        if key in {"bengaluru", "hyderabad", "goa", "mumbai", "pune", "chennai", "anantapur", "kurnool", "jaipur", "dubai", "singapore"}
    ]
    return {
        "default_thresholds_km": list(DEFAULT_THRESHOLDS_KM),
        "distance_note": "Distances are Haversine straight-line calculations (not road distance or driving time).",
        "booking_destinations": booking_dests,
        "preset_destinations": presets,
    }


class ThresholdAlertRequest(BaseModel):
    journey_id: str = Field(min_length=3, max_length=80)
    destination_name: str = Field(min_length=2, max_length=120)
    threshold_km: int = Field(ge=1, le=200)
    straight_line_km: float = Field(ge=0.0, le=5000.0)
    simulated: bool = False


@router.post("/alert")
def record_threshold_alert(
    payload: ThresholdAlertRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    """Deliver a single deduplicated arrival threshold notification (never stores GPS tracks)."""
    db_path = ensure_pms_db(request)
    mode_tag = "[Simulated Journey] " if payload.simulated else ""
    dedup_key = f"travel:{payload.journey_id}:km_{payload.threshold_km}"
    conn = get_connection(db_path)
    try:
        res = create_notification_safe(
            conn,
            user_id=int(user["user_id"]),
            category="travel",
            title=f"{mode_tag}Within {payload.threshold_km} km of {payload.destination_name}",
            message=(
                f"Straight-line distance to {payload.destination_name} is now "
                f"{payload.straight_line_km:.1f} km (threshold {payload.threshold_km} km crossed). "
                "This is straight-line geographical distance, not road distance."
            ),
            dedup_key=dedup_key,
            respect_preferences=True,
        )
        conn.commit()
        return {"status": "ok", "threshold_km": payload.threshold_km, **res}
    finally:
        conn.close()


NearbyCategory = Literal[
    "hotels",
    "veg_restaurants",
    "nonveg_restaurants",
    "attractions",
    "fuel",
    "ev_charging",
    "railway",
    "airport",
]


@router.get("/nearby")
def get_nearby_recommendations(
    request: Request,
    lat: float = Query(ge=-90.0, le=90.0),
    lon: float = Query(ge=-180.0, le=180.0),
    category: NearbyCategory = Query(default="hotels"),
    radius_km: float = Query(default=15.0, ge=1.0, le=50.0),
) -> dict[str, Any]:
    """Return real nearby SQLite hotels or OpenStreetMap Overpass POIs (never invents records)."""
    if category == "hotels":
        db_path = ensure_pms_db(request)
        conn = get_connection(db_path)
        try:
            rows = conn.execute(
                "SELECT hotel_code, hotel_name, city_name, state, star_rating, address, lat, lon, data_source FROM hotels"
            ).fetchall()
            matched: list[dict[str, Any]] = []
            for r in rows:
                d = haversine_km(lat, lon, float(r["lat"]), float(r["lon"]))
                if d <= radius_km:
                    matched.append(
                        {
                            "name": r["hotel_name"],
                            "hotel_code": r["hotel_code"],
                            "city": r["city_name"],
                            "star_rating": int(r["star_rating"]),
                            "address": r["address"],
                            "lat": float(r["lat"]),
                            "lon": float(r["lon"]),
                            "straight_line_km": round(d, 2),
                            "source": r["data_source"],
                        }
                    )
            matched.sort(key=lambda x: x["straight_line_km"])
            return {
                "status": "ok",
                "category": "hotels",
                "attribution": "TBO RouteIQ SQLite Catalog (Curated Kaggle TBO + Synthetic Seed)",
                "distance_type": "straight_line_haversine_km",
                "count": len(matched[:20]),
                "items": matched[:20],
            }
        finally:
            conn.close()

    # Overpass API query for real OpenStreetMap POIs (strict attribution, never fabricated)
    cache_key = f"{category}:{round(lat, 2)}:{round(lon, 2)}:{int(radius_km)}"
    cached = _OVERPASS_CACHE.get(cache_key)
    if cached and (time.time() - cached[0]) < _CACHE_TTL_S:
        return {
            "status": "ok",
            "category": category,
            "attribution": "© OpenStreetMap contributors (Overpass API)",
            "distance_type": "straight_line_haversine_km",
            "count": len(cached[1]),
            "items": cached[1],
        }

    radius_m = int(min(radius_km, 25.0) * 1000)
    osm_filter = OVERPASS_CATEGORY_FILTERS[category]
    ql = f"[out:json][timeout:4];({osm_filter}(around:{radius_m},{lat:.5f},{lon:.5f}););out body 15;"
    try:
        req = UrlRequest(
            "https://overpass-api.de/api/interpreter",
            data=urlencode({"data": ql}).encode("utf-8"),
            headers={"User-Agent": "TBO-RouteIQ-TravelAssistant/1.0"},
        )
        with urlopen(req, timeout=3.0) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        items: list[dict[str, Any]] = []
        for el in raw.get("elements", []):
            tags = el.get("tags") or {}
            name = (tags.get("name") or "").strip()
            if not name or "lat" not in el or "lon" not in el:
                continue
            d = haversine_km(lat, lon, float(el["lat"]), float(el["lon"]))
            items.append(
                {
                    "name": name,
                    "lat": round(float(el["lat"]), 6),
                    "lon": round(float(el["lon"]), 6),
                    "straight_line_km": round(d, 2),
                    "cuisine": tags.get("cuisine", ""),
                    "operator": tags.get("operator", ""),
                    "source": "OpenStreetMap",
                }
            )
        items.sort(key=lambda x: x["straight_line_km"])
        items = items[:15]
        _OVERPASS_CACHE[cache_key] = (time.time(), items)
        return {
            "status": "ok" if items else "empty",
            "category": category,
            "attribution": "© OpenStreetMap contributors (Overpass API)",
            "distance_type": "straight_line_haversine_km",
            "count": len(items),
            "items": items,
        }
    except (URLError, TimeoutError, OSError, ValueError):
        return {
            "status": "unavailable",
            "category": category,
            "attribution": "© OpenStreetMap contributors (Overpass API)",
            "distance_type": "straight_line_haversine_km",
            "count": 0,
            "items": [],
            "message": "External POI location service is currently unavailable or offline. No simulated POIs are invented.",
        }
