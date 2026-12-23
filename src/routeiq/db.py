"""SQLite hotel catalog matching the Kaggle TBO Hotels schema (SYNTHETIC seed).

Table: hotels
Columns:
- hotel_code (TEXT PRIMARY KEY)
- hotel_name (TEXT NOT NULL)
- city_name (TEXT NOT NULL)
- star_rating (INTEGER NOT NULL)
- facilities_json (TEXT NOT NULL)  -- JSON dict with food, spa, pool booleans
- nearby_attractions (TEXT NOT NULL)
- address (TEXT NOT NULL)
- lat (REAL NOT NULL)
- lon (REAL NOT NULL)
"""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Any

DEFAULT_DB_PATH = Path("routeiq.db")

_CITIES: dict[str, tuple[float, float, list[str], list[str]]] = {
    "Bengaluru": (
        12.9716,
        77.5946,
        ["Cubbon Park", "MG Road", "Vidhana Soudha", "Lalbagh Botanical Garden", "UB City"],
        ["Indiranagar", "Koramangala", "Whitefield", "Lavelle Road", "Residency Road"],
    ),
    "Hyderabad": (
        17.3850,
        78.4867,
        ["Charminar", "Hussain Sagar", "Golconda Fort", "HITEC City", "Salar Jung Museum"],
        ["Banjara Hills", "Jubilee Hills", "Gachibowli", "Madhapur", "Begumpet"],
    ),
    "Goa": (
        15.2993,
        74.1240,
        ["Baga Beach", "Calangute Beach", "Fort Aguada", "Basilica of Bom Jesus", "Anjuna Flea Market"],
        ["Candolim", "Panjim", "Vagator", "Colva", "Dona Paula"],
    ),
    "Dubai": (
        25.2048,
        55.2708,
        ["Burj Khalifa", "Dubai Mall", "Palm Jumeirah", "Dubai Marina", "Museum of the Future"],
        ["Downtown Dubai", "Business Bay", "JBR", "Deira", "Al Barsha"],
    ),
    "Singapore": (
        1.3521,
        103.8198,
        ["Marina Bay Sands", "Gardens by the Bay", "Sentosa Island", "Orchard Road", "Merlion Park"],
        ["Marina Bay", "Orchard", "Clarke Quay", "Bugis", "Sentosa"],
    ),
}

_BRAND_PREFIXES = [
    "Grand", "Royal", "Azure", "Meridian", "Crest",
    "Crown", "Solstice", "Imperial", "Harbor", "Summit",
]
_BRAND_SUFFIXES = [
    "Suites", "Residency", "Palace", "Retreat", "Hotel",
    "Regency", "Gardens", "Towers", "Bay", "Inn",
]


def _build_synthetic_hotels(count: int = 50) -> list[tuple[Any, ...]]:
    rows: list[tuple[Any, ...]] = []
    cities = list(_CITIES.keys())
    per_city = count // len(cities)
    idx = 0
    for city in cities:
        base_lat, base_lon, attractions, areas = _CITIES[city]
        for i in range(per_city):
            idx += 1
            hotel_code = f"HTL_{city[:3].upper()}_{i + 1:03d}"
            prefix = _BRAND_PREFIXES[i % len(_BRAND_PREFIXES)]
            suffix = _BRAND_SUFFIXES[(i + idx) % len(_BRAND_SUFFIXES)]
            hotel_name = f"{prefix} {city} {suffix}"
            star_rating = 3 + ((i + idx) % 3)  # 3, 4, or 5 stars
            facilities = {
                "food": True,
                "spa": star_rating >= 4 or (i % 2 == 0),
                "pool": star_rating >= 4 or (i % 3 == 0),
            }
            att_a = attractions[i % len(attractions)]
            att_b = attractions[(i + 1) % len(attractions)]
            nearby = f"{att_a}, {att_b}"
            area = areas[i % len(areas)]
            address = f"{10 + i * 7} {area}, {city}"
            lat = round(base_lat + ((i - 4.5) * 0.008), 6)
            lon = round(base_lon + ((i - 4.5) * 0.009), 6)
            rows.append(
                (
                    hotel_code,
                    hotel_name,
                    city,
                    star_rating,
                    json.dumps(facilities),
                    nearby,
                    address,
                    lat,
                    lon,
                )
            )
    return rows


def get_connection(db_path: str | Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: str | Path = DEFAULT_DB_PATH, *, seed_count: int = 50) -> int:
    """Create the hotels table if missing and auto-seed 50 synthetic hotels when empty."""
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS hotels (
                hotel_code TEXT PRIMARY KEY,
                hotel_name TEXT NOT NULL,
                city_name TEXT NOT NULL,
                star_rating INTEGER NOT NULL,
                facilities_json TEXT NOT NULL,
                nearby_attractions TEXT NOT NULL,
                address TEXT NOT NULL,
                lat REAL NOT NULL,
                lon REAL NOT NULL
            )
            """
        )
        cur = conn.execute("SELECT COUNT(*) FROM hotels")
        existing = int(cur.fetchone()[0])
        if existing == 0:
            rows = _build_synthetic_hotels(count=seed_count)
            conn.executemany(
                """
                INSERT INTO hotels (
                    hotel_code, hotel_name, city_name, star_rating,
                    facilities_json, nearby_attractions, address, lat, lon
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            conn.commit()
            return len(rows)
        conn.commit()
        return existing
    finally:
        conn.close()


def list_hotels(
    db_path: str | Path = DEFAULT_DB_PATH,
    *,
    city_name: str | None = None,
) -> list[dict[str, Any]]:
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        if city_name:
            cur = conn.execute(
                "SELECT * FROM hotels WHERE LOWER(city_name) = LOWER(?) ORDER BY hotel_code",
                (city_name,),
            )
        else:
            cur = conn.execute("SELECT * FROM hotels ORDER BY hotel_code")
        results: list[dict[str, Any]] = []
        for row in cur.fetchall():
            d = dict(row)
            d["facilities"] = json.loads(d["facilities_json"])
            results.append(d)
        return results
    finally:
        conn.close()
