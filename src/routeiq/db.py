"""SQLite hotel catalog matching the Kaggle TBO Hotels schema (SYNTHETIC seed).

Table: hotels
Columns:
- hotel_code (TEXT PRIMARY KEY)
- hotel_name (TEXT NOT NULL)
- city_name (TEXT NOT NULL)
- state (TEXT NOT NULL DEFAULT '')
- mandal_locality (TEXT NOT NULL DEFAULT '')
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
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CURATED_JSON = REPO_ROOT / "data" / "kaggle_hotels_curated.json"

_CITIES: dict[str, tuple[str, float, float, list[str], list[str]]] = {
    "Bengaluru": (
        "Karnataka",
        12.9716,
        77.5946,
        ["Cubbon Park", "MG Road", "Vidhana Soudha", "Lalbagh Botanical Garden", "UB City"],
        ["Indiranagar", "Koramangala", "Whitefield", "Lavelle Road", "Residency Road"],
    ),
    "Hyderabad": (
        "Telangana",
        17.3850,
        78.4867,
        ["Charminar", "Hussain Sagar", "Golconda Fort", "HITEC City", "Salar Jung Museum"],
        ["Banjara Hills", "Jubilee Hills", "Gachibowli", "Madhapur", "Begumpet"],
    ),
    "Goa": (
        "Goa",
        15.2993,
        74.1240,
        ["Baga Beach", "Calangute Beach", "Fort Aguada", "Basilica of Bom Jesus", "Anjuna Flea Market"],
        ["Candolim", "Panjim", "Vagator", "Colva", "Dona Paula"],
    ),
    "Dubai": (
        "Dubai (UAE)",
        25.2048,
        55.2708,
        ["Burj Khalifa", "Dubai Mall", "Palm Jumeirah", "Dubai Marina", "Museum of the Future"],
        ["Downtown Dubai", "Business Bay", "JBR", "Deira", "Al Barsha"],
    ),
    "Singapore": (
        "Singapore",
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

# 20 additional synthetic Indian hotels (1★–5★) across AP, Telangana, Karnataka, Goa, Maharashtra
_INDIA_EXTENDED_HOTELS: list[tuple[Any, ...]] = [
    # Andhra Pradesh — Anantapur & Tirupati
    ("HTL_ATP_001", "Sri Sai Comfort Lodge", "Anantapur", "Andhra Pradesh", "Anantapur Urban", 1, json.dumps({"food": True, "spa": False, "pool": False}), "Clock Tower, ISKCON Anantapur", "14 Subhash Road, Anantapur Urban, Anantapur", 14.6819, 77.6006),
    ("HTL_ATP_002", "Rayalaseema Heritage Inn", "Anantapur", "Andhra Pradesh", "Dharmavaram", 2, json.dumps({"food": True, "spa": False, "pool": False}), "Lepakshi Corridor, Silk Market", "28 Station Road, Dharmavaram, Anantapur", 14.4139, 77.7201),
    ("HTL_ATP_003", "Saptagiri Grand Residency", "Anantapur", "Andhra Pradesh", "Anantapur Urban", 3, json.dumps({"food": True, "spa": True, "pool": False}), "Penukonda Fort Route, ISKCON Temple", "72 Sapthagiri Circle, Anantapur", 14.6754, 77.5912),
    ("HTL_TPT_001", "Balaji Darshan Budget Stay", "Tirupati", "Andhra Pradesh", "Tirupati Urban", 1, json.dumps({"food": True, "spa": False, "pool": False}), "Govindaraja Swamy Temple, Railway Station", "19 Prakasam Road, Tirupati Urban, Tirupati", 13.6288, 79.4192),
    ("HTL_TPT_002", "Seshachalam Valley Suites", "Tirupati", "Andhra Pradesh", "Alipiri Foothills", 3, json.dumps({"food": True, "spa": True, "pool": True}), "Alipiri Gate, Kapila Theertham", "45 Alipiri Link Road, Tirupati", 13.6524, 79.4063),
    ("HTL_TPT_003", "Fortune Tirumala Crest Resort", "Tirupati", "Andhra Pradesh", "Chandragiri", 5, json.dumps({"food": True, "spa": True, "pool": True}), "Chandragiri Fort, Tirumala Bypass", "108 Renigunta Highway, Chandragiri, Tirupati", 13.5882, 79.3189),
    # Telangana — Hyderabad & Warangal
    ("HTL_HYD_101", "Deccan Express Transit Lodge", "Hyderabad", "Telangana", "Secunderabad", 1, json.dumps({"food": True, "spa": False, "pool": False}), "Secunderabad Junction, Tank Bund", "11 SD Road, Secunderabad, Hyderabad", 17.4399, 78.4983),
    ("HTL_HYD_102", "CyberCity Smart Pod Hotel", "Hyderabad", "Telangana", "Kondapur", 2, json.dumps({"food": True, "spa": False, "pool": False}), "HITEC City, Botanical Garden", "88 Kondapur Main Rd, Hyderabad", 17.4622, 78.3568),
    ("HTL_WGL_001", "Kakatiya Comfort Inn", "Warangal", "Telangana", "Kazipet", 2, json.dumps({"food": True, "spa": False, "pool": False}), "Thousand Pillar Temple, Kazipet Junction", "22 Station Road, Kazipet, Warangal", 17.9784, 79.5067),
    ("HTL_WGL_002", "Thousand Pillar Grand Hotel", "Warangal", "Telangana", "Hanamkonda", 4, json.dumps({"food": True, "spa": True, "pool": True}), "Warangal Fort, Bhadrakali Lake", "54 Nakkalagutta, Hanamkonda, Warangal", 18.0072, 79.5584),
    # Karnataka — Bengaluru & Mysuru
    ("HTL_BLR_101", "Silicon Valley Budget Hub", "Bengaluru", "Karnataka", "Electronic City", 1, json.dumps({"food": True, "spa": False, "pool": False}), "Infosys Campus, Neeladri Road", "9 Phase 1, Electronic City, Bengaluru", 12.8456, 77.6603),
    ("HTL_BLR_102", "Yelahanka Aero Transit Inn", "Bengaluru", "Karnataka", "Yelahanka", 2, json.dumps({"food": True, "spa": False, "pool": False}), "Kempegowda Airport Corridor, Yelahanka Lake", "31 BB Road, Yelahanka, Bengaluru", 13.1007, 77.5963),
    ("HTL_MYS_001", "Wodeyar Palace View Suites", "Mysuru", "Karnataka", "Chamundi Hill Rd", 4, json.dumps({"food": True, "spa": True, "pool": True}), "Mysore Palace, Chamundi Hills", "66 Nazarbad, Chamundi Hill Rd, Mysuru", 12.3051, 76.6552),
    ("HTL_MYS_002", "Royal Lalitha Heritage Palace", "Mysuru", "Karnataka", "Vijayanagar", 5, json.dumps({"food": True, "spa": True, "pool": True}), "Brindavan Gardens, St. Philomena Church", "14 Ring Road, Vijayanagar, Mysuru", 12.3274, 76.6186),
    # Goa — North & South Localities
    ("HTL_GOA_101", "Mapusa Backpacker Haven", "Goa", "Goa", "Mapusa", 1, json.dumps({"food": True, "spa": False, "pool": False}), "Mapusa Friday Market, Vagator Beach", "17 Market Square, Mapusa, Goa", 15.5937, 73.8143),
    ("HTL_GOA_102", "Palolem Palm Cove Cottages", "Goa", "Goa", "Canacona", 2, json.dumps({"food": True, "spa": False, "pool": True}), "Palolem Beach, Agonda Coast", "42 Beach Lane, Canacona, Goa", 15.0100, 74.0232),
    # Maharashtra — Mumbai & Pune
    ("HTL_MUM_001", "Andheri Business Transit Inn", "Mumbai", "Maharashtra", "Andheri East", 2, json.dumps({"food": True, "spa": False, "pool": False}), "CSMIA Airport, Powai Lake", "39 Marol Naka, Andheri East, Mumbai", 19.1136, 72.8697),
    ("HTL_MUM_002", "Colaba Seafront Crown Hotel", "Mumbai", "Maharashtra", "Colaba", 5, json.dumps({"food": True, "spa": True, "pool": True}), "Gateway of India, Marine Drive", "102 Apollo Bunder, Colaba, Mumbai", 18.9220, 72.8347),
    ("HTL_PUN_001", "Hinjewadi Tech Park Suites", "Pune", "Maharashtra", "Hinjewadi", 3, json.dumps({"food": True, "spa": True, "pool": True}), "Rajiv Gandhi Infotech Park, Balewadi Stadium", "55 Phase 2, Hinjewadi, Pune", 18.5913, 73.7389),
    ("HTL_PUN_002", "Koregaon Park Botanical Retreat", "Pune", "Maharashtra", "Koregaon Park", 4, json.dumps({"food": True, "spa": True, "pool": True}), "Osho Teerth Park, Aga Khan Palace", "18 Lane 7, Koregaon Park, Pune", 18.5362, 73.8940),
]


def _build_synthetic_hotels(count: int = 50) -> list[tuple[Any, ...]]:
    rows: list[tuple[Any, ...]] = []
    cities = list(_CITIES.keys())
    per_city = count // len(cities)
    idx = 0
    for city in cities:
        state_name, base_lat, base_lon, attractions, areas = _CITIES[city]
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
                    state_name,
                    area,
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
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def _ensure_geo_columns(conn: sqlite3.Connection) -> None:
    cols = {row[1] for row in conn.execute("PRAGMA table_info(hotels)").fetchall()}
    if "state" not in cols:
        conn.execute("ALTER TABLE hotels ADD COLUMN state TEXT NOT NULL DEFAULT ''")
    if "mandal_locality" not in cols:
        conn.execute("ALTER TABLE hotels ADD COLUMN mandal_locality TEXT NOT NULL DEFAULT ''")
    if "data_source" not in cols:
        conn.execute("ALTER TABLE hotels ADD COLUMN data_source TEXT NOT NULL DEFAULT 'SYNTHETIC'")
    if "country_name" not in cols:
        conn.execute("ALTER TABLE hotels ADD COLUMN country_name TEXT NOT NULL DEFAULT ''")
    if "description" not in cols:
        conn.execute("ALTER TABLE hotels ADD COLUMN description TEXT NOT NULL DEFAULT ''")
    if "approval_status" not in cols:
        conn.execute("ALTER TABLE hotels ADD COLUMN approval_status TEXT NOT NULL DEFAULT 'approved'")
    # Backfill existing base rows if migrated from an earlier schema
    for city, (state_name, _, _, _, areas) in _CITIES.items():
        conn.execute(
            "UPDATE hotels SET state = ? WHERE city_name = ? AND state = ''",
            (state_name, city),
        )
        conn.execute(
            "UPDATE hotels SET mandal_locality = ? WHERE city_name = ? AND mandal_locality = ''",
            (areas[0], city),
        )


def load_kaggle_curated_rows(
    curated_json_path: str | Path = DEFAULT_CURATED_JSON,
) -> list[tuple[Any, ...]]:
    """Load curated real-world Kaggle TBO hotels JSON into SQLite insert tuples."""
    path = Path(curated_json_path)
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    items = payload.get("hotels", []) if isinstance(payload, dict) else payload
    rows: list[tuple[Any, ...]] = []
    for item in items:
        fac = item.get("facilities") or {"food": True, "spa": False, "pool": False}
        rows.append(
            (
                str(item["hotel_code"]),
                str(item["hotel_name"]),
                str(item["city_name"]),
                str(item.get("state", "")),
                str(item.get("mandal_locality", item["city_name"])),
                int(item["star_rating"]),
                json.dumps(
                    {
                        "food": bool(fac.get("food", True)),
                        "spa": bool(fac.get("spa", False)),
                        "pool": bool(fac.get("pool", False)),
                    }
                ),
                str(item.get("nearby_attractions") or f"Central {item['city_name']}"),
                str(item["address"]),
                float(item["lat"]),
                float(item["lon"]),
                str(item.get("data_source", "KAGGLE_TBO_CURATED")),
                str(item.get("country_name", "")),
                str(item.get("description", "")),
            )
        )
    return rows


def init_db(
    db_path: str | Path = DEFAULT_DB_PATH,
    *,
    seed_count: int = 50,
    include_india_extended: bool = False,
    include_kaggle_curated: bool = False,
    curated_json_path: str | Path = DEFAULT_CURATED_JSON,
) -> int:
    """Create hotels table if missing, auto-seed 50 base hotels, and optionally add India + Kaggle curated hotels."""
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS hotels (
                hotel_code TEXT PRIMARY KEY,
                hotel_name TEXT NOT NULL,
                city_name TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT '',
                mandal_locality TEXT NOT NULL DEFAULT '',
                star_rating INTEGER NOT NULL,
                facilities_json TEXT NOT NULL,
                nearby_attractions TEXT NOT NULL,
                address TEXT NOT NULL,
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                data_source TEXT NOT NULL DEFAULT 'SYNTHETIC',
                country_name TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT ''
            )
            """
        )
        _ensure_geo_columns(conn)
        cur = conn.execute("SELECT COUNT(*) FROM hotels")
        existing = int(cur.fetchone()[0])
        if existing == 0:
            rows = _build_synthetic_hotels(count=seed_count)
            conn.executemany(
                """
                INSERT OR IGNORE INTO hotels (
                    hotel_code, hotel_name, city_name, state, mandal_locality,
                    star_rating, facilities_json, nearby_attractions, address, lat, lon
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
        if include_india_extended:
            conn.executemany(
                """
                INSERT OR IGNORE INTO hotels (
                    hotel_code, hotel_name, city_name, state, mandal_locality,
                    star_rating, facilities_json, nearby_attractions, address, lat, lon
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _INDIA_EXTENDED_HOTELS,
            )
        if include_kaggle_curated:
            curated_rows = load_kaggle_curated_rows(curated_json_path)
            if curated_rows:
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO hotels (
                        hotel_code, hotel_name, city_name, state, mandal_locality,
                        star_rating, facilities_json, nearby_attractions, address, lat, lon,
                        data_source, country_name, description
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    curated_rows,
                )
        conn.commit()
        return int(conn.execute("SELECT COUNT(*) FROM hotels").fetchone()[0])
    finally:
        conn.close()


def list_hotels(
    db_path: str | Path = DEFAULT_DB_PATH,
    *,
    city_name: str | None = None,
    state: str | None = None,
    mandal_locality: str | None = None,
    include_india_extended: bool = False,
    include_kaggle_curated: bool = False,
    curated_json_path: str | Path = DEFAULT_CURATED_JSON,
) -> list[dict[str, Any]]:
    init_db(
        db_path,
        include_india_extended=include_india_extended,
        include_kaggle_curated=include_kaggle_curated,
        curated_json_path=curated_json_path,
    )
    conn = get_connection(db_path)
    try:
        clauses: list[str] = []
        params: list[Any] = []
        if city_name and city_name.strip().lower() != "all":
            clauses.append("LOWER(city_name) = LOWER(?)")
            params.append(city_name.strip())
        if state and state.strip().lower() != "all":
            clauses.append("LOWER(state) = LOWER(?)")
            params.append(state.strip())
        if mandal_locality and mandal_locality.strip().lower() != "all":
            clauses.append("LOWER(mandal_locality) = LOWER(?)")
            params.append(mandal_locality.strip())

        sql = "SELECT * FROM hotels"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY hotel_code"

        cur = conn.execute(sql, params)
        results: list[dict[str, Any]] = []
        for row in cur.fetchall():
            d = dict(row)
            d["facilities"] = json.loads(d["facilities_json"])
            results.append(d)
        return results
    finally:
        conn.close()
