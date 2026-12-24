"""Transit Corridor Stopover Search geometry & junction-grouping utilities.

Supports real highway geometry via OSRM public routing API (`router.project-osrm.org`)
with a strict 2.5s timeout and deterministic offline/fallback highway polyline interpolation.
Computes fast Haversine point-to-polyline distances and groups stopovers into ordered
Interactive Junction Stops along the corridor.
"""

from __future__ import annotations

from collections import defaultdict
import json
import math
import re
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen

EARTH_RADIUS_KM = 6371.0088

# Canonical city coordinates (supplemented dynamically by SQLite hotel centroids)
KNOWN_CITY_COORDS: dict[str, tuple[float, float, str]] = {
    "bengaluru": (12.9716, 77.5946, "Bengaluru"),
    "bangalore": (12.9716, 77.5946, "Bengaluru"),
    "hyderabad": (17.3850, 78.4867, "Hyderabad"),
    "anantapur": (14.6819, 77.6006, "Anantapur"),
    "kurnool": (15.8281, 78.0373, "Kurnool"),
    "vijayawada": (16.5062, 80.6480, "Vijayawada"),
    "tirupati": (13.6288, 79.4192, "Tirupati"),
    "visakhapatnam": (17.6868, 83.2185, "Visakhapatnam"),
    "chennai": (13.0827, 80.2707, "Chennai"),
    "coimbatore": (11.0168, 76.9558, "Coimbatore"),
    "madurai": (9.9252, 78.1198, "Madurai"),
    "mysuru": (12.2958, 76.6394, "Mysuru"),
    "mysore": (12.2958, 76.6394, "Mysuru"),
    "mangaluru": (12.9141, 74.8560, "Mangaluru"),
    "hubballi": (15.3647, 75.1240, "Hubballi"),
    "hubli": (15.3647, 75.1240, "Hubballi"),
    "goa": (15.4909, 73.8278, "Goa"),
    "kochi": (9.9312, 76.2673, "Kochi"),
    "thiruvananthapuram": (8.5241, 76.9366, "Thiruvananthapuram"),
    "mumbai": (19.0760, 72.8777, "Mumbai"),
    "pune": (18.5204, 73.8567, "Pune"),
    "lonavala": (18.7557, 73.4091, "Lonavala"),
    "nashik": (19.9975, 73.7898, "Nashik"),
    "nagpur": (21.1458, 79.0882, "Nagpur"),
    "ahmedabad": (23.0225, 72.5714, "Ahmedabad"),
    "surat": (21.1702, 72.8311, "Surat"),
    "vadodara": (22.3072, 73.1812, "Vadodara"),
    "jaipur": (26.9124, 75.7873, "Jaipur"),
    "udaipur": (24.5854, 73.7125, "Udaipur"),
    "jodhpur": (26.2389, 73.0243, "Jodhpur"),
    "agra": (27.1767, 78.0081, "Agra"),
    "lucknow": (26.8467, 80.9462, "Lucknow"),
    "varanasi": (25.3176, 82.9739, "Varanasi"),
    "kolkata": (22.5726, 88.3639, "Kolkata"),
    "bhubaneswar": (20.2961, 85.8245, "Bhubaneswar"),
    "chandigarh": (30.7333, 76.7794, "Chandigarh"),
    "indore": (22.7196, 75.8577, "Indore"),
    "bhopal": (23.2599, 77.4126, "Bhopal"),
    "gurgaon": (28.4595, 77.0266, "Gurgaon"),
    "noida": (28.5355, 77.3910, "Noida"),
    "belagavi": (15.8497, 74.4977, "Belagavi"),
    "kolhapur": (16.7050, 74.2433, "Kolhapur"),
    "hosur": (12.7409, 77.8253, "Hosur"),
    "vellore": (12.9165, 79.1325, "Vellore"),
    "krishnagiri": (12.5186, 78.2137, "Krishnagiri"),
    "kanchipuram": (12.8342, 79.7036, "Kanchipuram"),
    "chitradurga": (14.2251, 76.3980, "Chitradurga"),
    "tumakuru": (13.3379, 77.1173, "Tumakuru"),
    "warangal": (17.9689, 79.5941, "Warangal"),
    "dubai": (25.2048, 55.2708, "Dubai"),
    "singapore": (1.3521, 103.8198, "Singapore"),
    "bangkok": (13.7563, 100.5018, "Bangkok"),
    "london": (51.5074, -0.1278, "London"),
    "paris": (48.8566, 2.3522, "Paris"),
    "tokyo": (35.6762, 139.6503, "Tokyo"),
    "new york": (40.7128, -74.0060, "New York"),
}

# Offline highway anchor waypoints for iconic Indian corridors (used only when OSRM is unavailable)
_HIGHWAY_WAYPOINTS: dict[tuple[str, str], list[tuple[float, float]]] = {
    ("bengaluru", "hyderabad"): [
        (13.4355, 77.7315),  # Chikkaballapur (NH 44)
        (14.6819, 77.6006),  # Anantapur (NH 44)
        (15.8281, 78.0373),  # Kurnool (NH 44)
        (16.7590, 78.1411),  # Jadcherla (NH 44)
    ],
    ("bengaluru", "goa"): [
        (13.3379, 77.1173),  # Tumakuru (NH 48)
        (14.2251, 76.3980),  # Chitradurga (NH 48)
        (15.3647, 75.1240),  # Hubballi (NH 48)
        (15.8497, 74.4977),  # Belagavi / Chorla-Anmod approach
    ],
    ("mumbai", "pune"): [
        (19.0330, 73.0297),  # Navi Mumbai
        (18.7557, 73.4091),  # Lonavala (Mumbai-Pune Expy)
    ],
    ("chennai", "bengaluru"): [
        (12.8342, 79.7036),  # Kanchipuram (NH 48)
        (12.9165, 79.1325),  # Vellore (NH 48)
        (12.5186, 78.2137),  # Krishnagiri (NH 48)
        (12.7409, 77.8253),  # Hosur (NH 44)
    ],
    ("hyderabad", "vijayawada"): [
        (17.1314, 79.6236),  # Suryapet (NH 65)
    ],
    ("mumbai", "goa"): [
        (18.7557, 73.4091),  # Lonavala
        (18.5204, 73.8567),  # Pune
        (16.7050, 74.2433),  # Kolhapur
        (15.8497, 74.4977),  # Belagavi
    ],
}

_COORD_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*[,|]\s*(-?\d+(?:\.\d+)?)\s*$")


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    rlat1, rlon1 = math.radians(lat1), math.radians(lon1)
    rlat2, rlon2 = math.radians(lat2), math.radians(lon2)
    dlat = rlat2 - rlat1
    dlon = rlon2 - rlon1
    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(rlat1) * math.cos(rlat2) * math.sin(dlon / 2.0) ** 2
    )
    return 2.0 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def resolve_endpoint(
    raw: str, hotels: list[dict[str, Any]]
) -> tuple[float, float, str]:
    """Resolve a city name or 'lat,lng' string to (lat, lon, display_label)."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("Origin and destination are required.")

    m = _COORD_RE.match(text)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            raise ValueError(f"Coordinates out of range: {text}")
        return lat, lon, f"{lat:.4f}, {lon:.4f}"

    key = text.lower()
    if key in KNOWN_CITY_COORDS:
        return KNOWN_CITY_COORDS[key]

    # Dynamic centroid fallback from SQLite catalog
    pts = [
        (float(h["lat"]), float(h["lon"]), str(h["city_name"]))
        for h in hotels
        if str(h.get("city_name", "")).strip().lower() == key
    ]
    if pts:
        lat = sum(p[0] for p in pts) / len(pts)
        lon = sum(p[1] for p in pts) / len(pts)
        return round(lat, 6), round(lon, 6), pts[0][2]

    # Partial prefix fallback
    for cname, val in KNOWN_CITY_COORDS.items():
        if key in cname or cname in key:
            return val

    raise ValueError(
        f"Unknown location '{text}'. Enter a supported city name (e.g., Bengaluru, Hyderabad) or 'lat,lng'."
    )


def _downsample_polyline(
    coords: list[tuple[float, float]], max_points: int = 180
) -> list[tuple[float, float]]:
    if len(coords) <= max_points:
        return coords
    step = (len(coords) - 1) / float(max_points - 1)
    sampled = [coords[int(round(i * step))] for i in range(max_points - 1)]
    sampled.append(coords[-1])
    return sampled


def _interpolate_waypoints(
    waypoints: list[tuple[float, float]], points_per_leg: int = 14
) -> list[tuple[float, float]]:
    poly: list[tuple[float, float]] = []
    for idx in range(len(waypoints) - 1):
        lat1, lon1 = waypoints[idx]
        lat2, lon2 = waypoints[idx + 1]
        for s in range(points_per_leg):
            t = s / float(points_per_leg)
            poly.append((round(lat1 + (lat2 - lat1) * t, 6), round(lon1 + (lon2 - lon1) * t, 6)))
    poly.append(waypoints[-1])
    return poly


def _polyline_cumulative_km(poly: list[tuple[float, float]]) -> list[float]:
    cum = [0.0]
    for i in range(1, len(poly)):
        cum.append(cum[-1] + haversine_km(poly[i - 1][0], poly[i - 1][1], poly[i][0], poly[i][1]))
    return cum


def fetch_corridor_route(
    origin: tuple[float, float, str],
    destination: tuple[float, float, str],
    *,
    osrm_timeout_s: float = 2.5,
    allow_osrm: bool = True,
) -> dict[str, Any]:
    """Fetch real highway polyline via OSRM (2.5s timeout), falling back to smooth highway interpolation."""
    lat1, lon1, label1 = origin
    lat2, lon2, label2 = destination

    if allow_osrm:
        url = (
            f"https://router.project-osrm.org/route/v1/driving/"
            f"{lon1:.6f},{lat1:.6f};{lon2:.6f},{lat2:.6f}"
            f"?overview=full&geometries=geojson"
        )
        try:
            req = Request(url, headers={"User-Agent": "TBO-RouteIQ-Corridor/1.0"})
            with urlopen(req, timeout=osrm_timeout_s) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            routes = payload.get("routes") or []
            if routes and routes[0].get("geometry", {}).get("coordinates"):
                raw_coords = routes[0]["geometry"]["coordinates"]
                poly = _downsample_polyline(
                    [(round(float(c[1]), 6), round(float(c[0]), 6)) for c in raw_coords],
                    max_points=180,
                )
                dist_km = round(float(routes[0].get("distance", 0.0)) / 1000.0, 1)
                dur_min = round(float(routes[0].get("duration", 0.0)) / 60.0, 0)
                return {
                    "route_source": "osrm_highway",
                    "polyline": poly,
                    "distance_km": dist_km,
                    "duration_min": int(dur_min),
                    "origin": {"name": label1, "lat": lat1, "lon": lon1},
                    "destination": {"name": label2, "lat": lat2, "lon": lon2},
                }
        except (URLError, TimeoutError, OSError, ValueError, KeyError):
            pass

    # Deterministic offline / fallback polyline
    k_fwd = (label1.lower(), label2.lower())
    k_rev = (label2.lower(), label1.lower())
    mids: list[tuple[float, float]] = []
    if k_fwd in _HIGHWAY_WAYPOINTS:
        mids = list(_HIGHWAY_WAYPOINTS[k_fwd])
    elif k_rev in _HIGHWAY_WAYPOINTS:
        mids = list(reversed(_HIGHWAY_WAYPOINTS[k_rev]))

    waypoints = [(lat1, lon1), *mids, (lat2, lon2)]
    poly = _interpolate_waypoints(waypoints, points_per_leg=max(10, 60 // max(1, len(waypoints) - 1)))
    cum = _polyline_cumulative_km(poly)
    total_km = round(cum[-1] * (1.08 if mids else 1.18), 1)
    dur_min = int(round((total_km / 62.0) * 60.0))
    return {
        "route_source": "interpolated_fallback",
        "polyline": poly,
        "distance_km": total_km,
        "duration_min": dur_min,
        "origin": {"name": label1, "lat": lat1, "lon": lon1},
        "destination": {"name": label2, "lat": lat2, "lon": lon2},
    }


def filter_hotels_along_corridor(
    hotels: list[dict[str, Any]],
    polyline: list[tuple[float, float]],
    *,
    buffer_km: float = 15.0,
    min_stars: int = 1,
    max_stars: int = 5,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Filter hotels within `buffer_km` of `polyline` and group into ordered Interactive Junction Stops."""
    if len(polyline) < 2:
        return [], []

    cum_km = _polyline_cumulative_km(polyline)
    lats = [p[0] for p in polyline]
    lons = [p[1] for p in polyline]
    lat_pad = (buffer_km / 111.0) + 0.08
    mean_lat_rad = math.radians(sum(lats) / len(lats))
    lon_scale = max(0.15, math.cos(mean_lat_rad))
    lon_pad = (buffer_km / (111.0 * lon_scale)) + 0.08

    min_lat, max_lat = min(lats) - lat_pad, max(lats) + lat_pad
    min_lon, max_lon = min(lons) - lon_pad, max(lons) + lon_pad

    # Precompute tangent-plane segment vectors for fast projection
    seg_meta: list[tuple[float, float, float, float, float, float, float, float]] = []
    for i in range(len(polyline) - 1):
        a_lat, a_lon = polyline[i]
        b_lat, b_lon = polyline[i + 1]
        cos_m = math.cos(math.radians((a_lat + b_lat) * 0.5))
        dx = (b_lon - a_lon) * cos_m
        dy = b_lat - a_lat
        seg_len_sq = dx * dx + dy * dy
        seg_km = cum_km[i + 1] - cum_km[i]
        seg_meta.append((a_lat, a_lon, b_lat, b_lon, cos_m, seg_len_sq, cum_km[i], seg_km))

    matched: list[dict[str, Any]] = []
    for h in hotels:
        star = int(h.get("star_rating", 3))
        if star < min_stars or star > max_stars:
            continue
        hlat = float(h["lat"])
        hlon = float(h["lon"])
        if not (min_lat <= hlat <= max_lat and min_lon <= hlon <= max_lon):
            continue

        best_dist = float("inf")
        best_km_along = 0.0

        for a_lat, a_lon, b_lat, b_lon, cos_m, seg_len_sq, base_km, seg_km in seg_meta:
            if seg_len_sq <= 1e-12:
                t = 0.0
            else:
                px = (hlon - a_lon) * cos_m
                py = hlat - a_lat
                dx = (b_lon - a_lon) * cos_m
                dy = b_lat - a_lat
                t = max(0.0, min(1.0, (px * dx + py * dy) / seg_len_sq))
            proj_lat = a_lat + (b_lat - a_lat) * t
            proj_lon = a_lon + (b_lon - a_lon) * t
            d = haversine_km(hlat, hlon, proj_lat, proj_lon)
            if d < best_dist:
                best_dist = d
                best_km_along = base_km + seg_km * t

        if best_dist <= buffer_km:
            enriched = dict(h)
            enriched["detour_km"] = round(best_dist, 1)
            enriched["corridor_km"] = round(best_km_along, 1)
            enriched["junction"] = str(h.get("city_name") or h.get("mandal_locality") or "Stopover")
            matched.append(enriched)

    matched.sort(key=lambda item: (item["corridor_km"], item["detour_km"], -int(item["star_rating"])))

    # Group matched stopovers into Interactive Junction Stops ordered by km_from_origin
    by_junc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for m in matched:
        by_junc[m["junction"]].append(m)

    junctions: list[dict[str, Any]] = []
    for jname, items in by_junc.items():
        kms = sorted(x["corridor_km"] for x in items)
        med_km = kms[len(kms) // 2]
        avg_lat = sum(float(x["lat"]) for x in items) / len(items)
        avg_lon = sum(float(x["lon"]) for x in items) / len(items)
        avg_detour = sum(float(x["detour_km"]) for x in items) / len(items)
        junctions.append(
            {
                "junction": jname,
                "state": items[0].get("state", ""),
                "hotel_count": len(items),
                "km_from_origin": round(med_km, 1),
                "avg_detour_km": round(avg_detour, 1),
                "lat": round(avg_lat, 6),
                "lon": round(avg_lon, 6),
            }
        )
    junctions.sort(key=lambda j: j["km_from_origin"])
    return matched, junctions
