"""Streaming ETL to import a curated real-world hotel subset from local Kaggle TBO dataset.

Reads `C:\\Users\\NANI\\Downloads\\archive\\hotels.csv` (or streams directly from
`C:\\Users\\NANI\\Downloads\\archive.zip` via zipfile + io.TextIOWrapper without extracting)
in constant memory, filters to major Indian cities, highway transit junctions, and top
global hubs, cleans HTML/ratings/GPS, balances across cities and 1★–5★ tiers, and writes
`data/kaggle_hotels_curated.json` (~1,200–1,800 hotels, strictly < 3 MB).

NEVER copies or commits `hotels.csv` or `archive.zip` into the repository.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import html
import io
import json
import math
from pathlib import Path
import re
import sqlite3
import sys
from typing import Any, Iterator
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
from routeiq.corridor import KNOWN_CITY_COORDS, haversine_km  # noqa: E402
DEFAULT_SOURCE_DIR = Path(r"C:\Users\NANI\Downloads\archive")
DEFAULT_SOURCE_ZIP = Path(r"C:\Users\NANI\Downloads\archive.zip")
DEFAULT_OUTPUT_JSON = REPO_ROOT / "data" / "kaggle_hotels_curated.json"

RATING_MAP: dict[str, int] = {
    "onestar": 1,
    "1": 1,
    "1star": 1,
    "twostar": 2,
    "2": 2,
    "2star": 2,
    "threestar": 3,
    "3": 3,
    "3star": 3,
    "fourstar": 4,
    "4": 4,
    "4star": 4,
    "fivestar": 5,
    "5": 5,
    "5star": 5,
}

# (country_code, canonical_city, state_name, aliases)
TARGET_MARKETS: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    # Major Indian metros & regional capitals
    ("IN", "Bengaluru", "Karnataka", ("bengaluru", "bangalore")),
    ("IN", "Hyderabad", "Telangana", ("hyderabad", "secunderabad")),
    ("IN", "Anantapur", "Andhra Pradesh", ("anantapur", "anantapuramu")),
    ("IN", "Kurnool", "Andhra Pradesh", ("kurnool",)),
    ("IN", "Vijayawada", "Andhra Pradesh", ("vijayawada",)),
    ("IN", "Tirupati", "Andhra Pradesh", ("tirupati", "tirumala")),
    ("IN", "Visakhapatnam", "Andhra Pradesh", ("visakhapatnam", "vishakhapatnam", "vizag")),
    ("IN", "Chennai", "Tamil Nadu", ("chennai", "madras")),
    ("IN", "Coimbatore", "Tamil Nadu", ("coimbatore",)),
    ("IN", "Madurai", "Tamil Nadu", ("madurai",)),
    ("IN", "Mysuru", "Karnataka", ("mysuru", "mysore")),
    ("IN", "Mangaluru", "Karnataka", ("mangaluru", "mangalore")),
    ("IN", "Hubballi", "Karnataka", ("hubballi", "hubli", "dharwad", "hubli-dharwad")),
    (
        "IN",
        "Goa",
        "Goa",
        (
            "goa", "north goa", "south goa", "panaji", "panjim", "calangute",
            "candolim", "baga", "colva", "vagator", "anjuna", "margao", "benaulim",
        ),
    ),
    ("IN", "Kochi", "Kerala", ("kochi", "cochin", "ernakulam")),
    ("IN", "Thiruvananthapuram", "Kerala", ("thiruvananthapuram", "trivandrum", "kovalam")),
    ("IN", "Mumbai", "Maharashtra", ("mumbai", "bombay", "navi mumbai")),
    ("IN", "Pune", "Maharashtra", ("pune", "poona")),
    ("IN", "Nashik", "Maharashtra", ("nashik", "nasik")),
    ("IN", "Nagpur", "Maharashtra", ("nagpur",)),
    ("IN", "Ahmedabad", "Gujarat", ("ahmedabad",)),
    ("IN", "Surat", "Gujarat", ("surat",)),
    ("IN", "Vadodara", "Gujarat", ("vadodara", "baroda")),
    ("IN", "Jaipur", "Rajasthan", ("jaipur",)),
    ("IN", "Udaipur", "Rajasthan", ("udaipur",)),
    ("IN", "Jodhpur", "Rajasthan", ("jodhpur",)),
    ("IN", "Agra", "Uttar Pradesh", ("agra",)),
    ("IN", "Lucknow", "Uttar Pradesh", ("lucknow",)),
    ("IN", "Varanasi", "Uttar Pradesh", ("varanasi", "benares", "banaras")),
    ("IN", "Kolkata", "West Bengal", ("kolkata", "calcutta")),
    ("IN", "Bhubaneswar", "Odisha", ("bhubaneswar", "bhubaneshwar")),
    ("IN", "Chandigarh", "Chandigarh", ("chandigarh",)),
    ("IN", "Indore", "Madhya Pradesh", ("indore",)),
    ("IN", "Bhopal", "Madhya Pradesh", ("bhopal",)),
    ("IN", "Gurgaon", "Haryana", ("gurgaon", "gurugram")),
    ("IN", "Noida", "Uttar Pradesh", ("noida", "greater noida")),
    # Key Indian highway transit junctions (NH 44, NH 48, Mumbai-Pune, Chennai-BLR)
    ("IN", "Lonavala", "Maharashtra", ("lonavala", "khandala")),
    ("IN", "Belagavi", "Karnataka", ("belgaum", "belagavi")),
    ("IN", "Kolhapur", "Maharashtra", ("kolhapur",)),
    ("IN", "Hosur", "Tamil Nadu", ("hosur",)),
    ("IN", "Vellore", "Tamil Nadu", ("vellore",)),
    ("IN", "Krishnagiri", "Tamil Nadu", ("krishnagiri",)),
    ("IN", "Kanchipuram", "Tamil Nadu", ("kanchipuram", "kancheepuram")),
    ("IN", "Chitradurga", "Karnataka", ("chitradurga", "davangere")),
    ("IN", "Tumakuru", "Karnataka", ("tumkur", "tumakuru")),
    # Top global hubs
    ("AE", "Dubai", "Dubai (UAE)", ("dubai",)),
    ("SG", "Singapore", "Singapore", ("singapore",)),
    ("TH", "Bangkok", "Bangkok", ("bangkok",)),
    ("GB", "London", "Greater London", ("london",)),
    ("FR", "Paris", "Ile-de-France", ("paris",)),
    ("JP", "Tokyo", "Tokyo", ("tokyo",)),
    ("US", "New York", "New York", ("new york", "new york city", "manhattan")),
)

# Exact lookup + compiled word-boundary patterns for safe alias matching
_CITY_LOOKUP: dict[tuple[str, str], tuple[str, str]] = {}
_CITY_PATTERNS: dict[str, list[tuple[re.Pattern[str], tuple[str, str]]]] = defaultdict(list)
for _cc, _canon, _st, _aliases in TARGET_MARKETS:
    for _al in _aliases:
        _CITY_LOOKUP[(_cc, _al)] = (_canon, _st)
        _CITY_PATTERNS[_cc].append(
            (re.compile(rf"\b{re.escape(_al)}\b", re.IGNORECASE), (_canon, _st))
        )
        if _cc == "GB":
            _CITY_LOOKUP[("UK", _al)] = (_canon, _st)
            _CITY_PATTERNS["UK"].append(
                (re.compile(rf"\b{re.escape(_al)}\b", re.IGNORECASE), (_canon, _st))
            )

_TARGET_COUNTRIES: frozenset[str] = frozenset({"IN", "AE", "SG", "TH", "GB", "UK", "FR", "JP", "US"})
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def strip_html(text: str, max_len: int = 160) -> str:
    if not text:
        return ""
    cleaned = _TAG_RE.sub(" ", html.unescape(text))
    cleaned = _WS_RE.sub(" ", cleaned).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def parse_rating(raw: str) -> int | None:
    if not raw:
        return None
    norm = re.sub(r"[\s_-]+", "", raw.strip().lower())
    if norm in ("all", "none", "null", "na", ""):
        return None
    return RATING_MAP.get(norm)


def parse_map_coords(raw: str) -> tuple[float, float] | None:
    if not raw:
        return None
    sep = "|" if "|" in raw else ("," if "," in raw else None)
    if sep is None:
        return None
    parts = [p.strip() for p in raw.split(sep)]
    if len(parts) < 2:
        return None
    try:
        lat = float(parts[0])
        lon = float(parts[1])
    except ValueError:
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    if lat == 0.0 and lon == 0.0:
        return None
    return round(lat, 6), round(lon, 6)


def parse_facilities_flags(raw_facilities: str) -> dict[str, bool]:
    low = raw_facilities.lower()
    return {
        "food": any(k in low for k in ("restaurant", "breakfast", "dining", "cafe", "coffee", "bar", "food", "buffet")),
        "spa": any(k in low for k in ("spa", "massage", "sauna", "wellness", "steam")),
        "pool": any(k in low for k in ("pool", "swimming")),
    }


def extract_attractions(raw_attractions: str, city: str) -> str:
    cleaned = strip_html(raw_attractions, max_len=140)
    if not cleaned:
        return f"Central {city}, Local Landmarks"
    cleaned = re.sub(r"Distances are displayed to the nearest[^.]*\.", "", cleaned, flags=re.I).strip()
    cleaned = re.sub(r"\s*-\s*\d+(\.\d+)?\s*(km|mi)\s*/\s*\d+(\.\d+)?\s*(mi|km)", "", cleaned, flags=re.I)
    cleaned = _WS_RE.sub(" ", cleaned).strip(" ,;-")
    return cleaned[:115].rstrip(" ,;-") or f"Central {city}, Local Landmarks"


def match_target_city(country_code: str, raw_city: str) -> tuple[str, str] | None:
    cc = country_code.strip().upper()
    if cc not in _TARGET_COUNTRIES:
        return None
    low = raw_city.strip().lower()
    direct = _CITY_LOOKUP.get((cc, low))
    if direct is not None:
        return direct
    first_part = low.split(",")[0].strip()
    direct2 = _CITY_LOOKUP.get((cc, first_part))
    if direct2 is not None:
        return direct2
    for pat, val in _CITY_PATTERNS.get(cc, ()):
        if pat.search(first_part):
            return val
    return None


def iter_source_rows(source_dir: Path, source_zip: Path) -> Iterator[dict[str, str]]:
    """Stream rows directly from `archive/hotels.csv` or `archive.zip` without extracting."""
    csv.field_size_limit(min(sys.maxsize, 10_000_000))
    csv_file = source_dir / "hotels.csv"

    if source_dir.is_dir() and csv_file.exists():
        with csv_file.open("r", encoding="utf-8", errors="ignore", newline="") as fh:
            yield from _iter_csv_filtered(fh)
        return

    if source_zip.exists():
        with zipfile.ZipFile(source_zip, "r") as zf:
            csv_members = [n for n in zf.namelist() if n.lower().endswith(".csv")]
            if not csv_members:
                raise FileNotFoundError(f"No CSV file found inside {source_zip}")
            with zf.open(csv_members[0], "r") as raw_bin:
                with io.TextIOWrapper(raw_bin, encoding="utf-8", errors="ignore", newline="") as fh:
                    yield from _iter_csv_filtered(fh)
        return

    raise FileNotFoundError(
        f"Neither {csv_file} nor {source_zip} exists. Provide --source-dir or --source-zip."
    )


def _iter_csv_filtered(fh: io.TextIOBase) -> Iterator[dict[str, str]]:
    reader = csv.reader(fh)
    raw_header = next(reader, None)
    if not raw_header:
        return
    headers = [h.strip() for h in raw_header]
    idx_map = {h: i for i, h in enumerate(headers)}
    cc_idx = idx_map.get("countyCode", 0)

    for row in reader:
        if len(row) <= cc_idx:
            continue
        cc = row[cc_idx].strip().upper()
        if cc not in _TARGET_COUNTRIES:
            continue
        yield {
            headers[i]: row[i]
            for i in range(min(len(headers), len(row)))
        }


def run_etl(
    *,
    source_dir: Path = DEFAULT_SOURCE_DIR,
    source_zip: Path = DEFAULT_SOURCE_ZIP,
    output_json: Path = DEFAULT_OUTPUT_JSON,
    max_total: int = 1650,
    per_bucket_cap: int = 9,
    per_city_cap: int = 42,
) -> list[dict[str, Any]]:
    buckets: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    seen_codes: set[str] = set()
    seen_names: set[tuple[str, str]] = set()
    scanned_target_country = 0

    for row in iter_source_rows(source_dir, source_zip):
        scanned_target_country += 1
        cc = row.get("countyCode", "").strip().upper()
        if cc == "UK":
            cc = "GB"
        raw_city = row.get("cityName", "").strip()
        matched = match_target_city(cc, raw_city)
        if matched is None:
            continue

        canon_city, state_name = matched
        rating = parse_rating(row.get("HotelRating", ""))
        if rating is None:
            continue

        bkey = (canon_city, rating)
        if len(buckets[bkey]) >= per_bucket_cap:
            continue

        coords = parse_map_coords(row.get("Map", ""))
        if coords is None:
            continue
        city_ref = KNOWN_CITY_COORDS.get(canon_city.lower())
        if city_ref is not None:
            if haversine_km(coords[0], coords[1], city_ref[0], city_ref[1]) > 85.0:
                continue

        hotel_name = strip_html(row.get("HotelName", ""), max_len=85)
        raw_code = row.get("HotelCode", "").strip()
        address = strip_html(row.get("Address", ""), max_len=125)
        if not hotel_name or not raw_code or not address:
            continue

        hotel_code = f"KGL_{raw_code}"
        name_key = (canon_city.lower(), hotel_name.lower())
        if hotel_code in seen_codes or name_key in seen_names:
            continue

        raw_fac = strip_html(row.get("HotelFacilities", ""), max_len=140)
        fac_flags = parse_facilities_flags(raw_fac)
        if not fac_flags["food"] and rating >= 3:
            fac_flags["food"] = True

        attractions = extract_attractions(row.get("Attractions", ""), canon_city)
        desc = strip_html(row.get("Description", ""), max_len=130)
        mandal = _WS_RE.sub(" ", raw_city.split(",")[0]).strip() or canon_city

        seen_codes.add(hotel_code)
        seen_names.add(name_key)
        buckets[bkey].append(
            {
                "hotel_code": hotel_code,
                "hotel_name": hotel_name,
                "city_name": canon_city,
                "state": state_name,
                "mandal_locality": mandal,
                "country_code": cc,
                "country_name": row.get("countyName", "").strip() or cc,
                "star_rating": rating,
                "facilities": fac_flags,
                "nearby_attractions": attractions,
                "description": desc,
                "address": address,
                "lat": coords[0],
                "lon": coords[1],
                "data_source": "KAGGLE_TBO_CURATED",
            }
        )

    # Assemble balanced curated list up to max_total across cities & 1★–5★
    curated: list[dict[str, Any]] = []
    city_counts: Counter[str] = Counter()

    for slot in range(per_bucket_cap):
        for star in range(1, 6):
            for _, canon_city, _, _ in TARGET_MARKETS:
                if len(curated) >= max_total:
                    break
                if city_counts[canon_city] >= per_city_cap:
                    continue
                items = buckets.get((canon_city, star), [])
                if slot < len(items):
                    curated.append(items[slot])
                    city_counts[canon_city] += 1

    output_json.parent.mkdir(parents=True, exist_ok=True)
    with output_json.open("w", encoding="utf-8") as out:
        json.dump(
            {
                "source": "Kaggle TBO Hotels Dataset (expanded curated real-world subset)",
                "data_source": "KAGGLE_TBO_CURATED",
                "count": len(curated),
                "cities_covered": len(city_counts),
                "scanned_target_country_rows": scanned_target_country,
                "hotels": curated,
            },
            out,
            separators=(",", ":"),
            ensure_ascii=False,
        )

    size_bytes = output_json.stat().st_size
    print(f"Scanned {scanned_target_country:,} rows in target countries.")
    print(f"Curated {len(curated)} clean hotels across {len(city_counts)} cities -> {output_json} ({size_bytes:,} bytes / {size_bytes/1024:.1f} KB / {size_bytes/(1024*1024):.2f} MB)")
    if size_bytes >= 3_000_000:
        raise RuntimeError(f"Curated JSON exceeded 3 MB ({size_bytes} bytes)!")

    by_city = Counter(h["city_name"] for h in curated)
    by_star = Counter(h["star_rating"] for h in curated)
    print("\nCounts by City:")
    for city, cnt in sorted(by_city.items()):
        print(f"  {city:20s}: {cnt}")
    print("\nCounts by Star Rating:")
    for star in range(1, 6):
        print(f"  {star}★ : {by_star.get(star, 0)}")

    return curated


def main() -> None:
    parser = argparse.ArgumentParser(description="Stream & curate Kaggle TBO hotels into data/kaggle_hotels_curated.json")
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR)
    parser.add_argument("--source-zip", type=Path, default=DEFAULT_SOURCE_ZIP)
    parser.add_argument("--output-json", type=Path, default=DEFAULT_OUTPUT_JSON)
    parser.add_argument("--max-total", type=int, default=1650)
    args = parser.parse_args()

    run_etl(
        source_dir=args.source_dir,
        source_zip=args.source_zip,
        output_json=args.output_json,
        max_total=args.max_total,
    )

    # Sync curated rows cleanly into active local SQLite catalog (preserving all 70 seeded hotels intact)
    from routeiq.db import DEFAULT_DB_PATH, get_connection, init_db  # noqa: E402

    db_file = REPO_ROOT / DEFAULT_DB_PATH
    init_db(db_file, include_india_extended=True, include_kaggle_curated=False)
    conn = get_connection(db_file)
    try:
        conn.execute("DELETE FROM hotels WHERE data_source = 'KAGGLE_TBO_CURATED'")
        conn.commit()
    finally:
        conn.close()

    total_db = init_db(
        db_file,
        include_india_extended=True,
        include_kaggle_curated=True,
    )
    print(f"\nActive SQLite catalog (`routeiq.db`) total hotels: {total_db}")


if __name__ == "__main__":
    main()
