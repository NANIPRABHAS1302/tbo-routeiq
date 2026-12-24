"""Streaming ETL to import a curated real-world hotel subset from local Kaggle TBO dataset.

Reads `C:\\Users\\NANI\\Downloads\\archive\\hotels.csv` (or streams directly from
`C:\\Users\\NANI\\Downloads\\archive.zip` via zipfile + io.TextIOWrapper without extracting)
in constant memory, filters to key India/Dubai/Singapore markets, cleans HTML/ratings/GPS,
balances across cities and 1★–5★ tiers, and writes `data/kaggle_hotels_curated.json` (< 1 MB).

NEVER copies or commits `hotels.csv` or `archive.zip` into the repository.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import html
import io
import json
from pathlib import Path
import re
import sys
from typing import Any, Iterator
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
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
    ("IN", "Bengaluru", "Karnataka", ("bengaluru", "bangalore")),
    ("IN", "Hyderabad", "Telangana", ("hyderabad", "secunderabad")),
    ("IN", "Mumbai", "Maharashtra", ("mumbai", "bombay")),
    ("IN", "New Delhi", "Delhi", ("new delhi", "delhi")),
    (
        "IN",
        "Goa",
        "Goa",
        (
            "goa", "north goa", "south goa", "panaji", "panjim", "calangute",
            "candolim", "baga", "colva", "vagator", "anjuna", "margao", "benaulim",
        ),
    ),
    ("IN", "Chennai", "Tamil Nadu", ("chennai", "madras")),
    ("IN", "Jaipur", "Rajasthan", ("jaipur",)),
    ("IN", "Kochi", "Kerala", ("kochi", "cochin", "ernakulam")),
    ("IN", "Kolkata", "West Bengal", ("kolkata", "calcutta")),
    ("IN", "Pune", "Maharashtra", ("pune", "poona")),
    ("AE", "Dubai", "Dubai (UAE)", ("dubai",)),
    ("SG", "Singapore", "Singapore", ("singapore",)),
)

# Fast lookup: (country_code, lowered_alias) -> (canonical_city, state_name)
_CITY_LOOKUP: dict[tuple[str, str], tuple[str, str]] = {}
for _cc, _canon, _st, _aliases in TARGET_MARKETS:
    for _al in _aliases:
        _CITY_LOOKUP[(_cc, _al)] = (_canon, _st)

_TARGET_COUNTRIES: frozenset[str] = frozenset({"IN", "AE", "SG"})
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def strip_html(text: str, max_len: int = 220) -> str:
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
    cleaned = strip_html(raw_attractions, max_len=160)
    if not cleaned:
        return f"Central {city}, Local Landmarks"
    # Keep first 2-3 short attraction phrases
    cleaned = re.sub(r"Distances are displayed to the nearest[^.]*\.", "", cleaned, flags=re.I).strip()
    cleaned = re.sub(r"\s*-\s*\d+(\.\d+)?\s*(km|mi)\s*/\s*\d+(\.\d+)?\s*(mi|km)", "", cleaned, flags=re.I)
    cleaned = _WS_RE.sub(" ", cleaned).strip(" ,;-")
    return cleaned[:130].rstrip(" ,;-") or f"Central {city}, Local Landmarks"


def match_target_city(country_code: str, raw_city: str) -> tuple[str, str] | None:
    cc = country_code.strip().upper()
    if cc not in _TARGET_COUNTRIES:
        return None
    low = raw_city.strip().lower()
    direct = _CITY_LOOKUP.get((cc, low))
    if direct is not None:
        return direct
    # Handle city strings like "Bangalore, Karnataka" or "North Goa"
    first_part = low.split(",")[0].strip()
    direct2 = _CITY_LOOKUP.get((cc, first_part))
    if direct2 is not None:
        return direct2
    for (_c, alias), val in _CITY_LOOKUP.items():
        if _c == cc and alias in first_part:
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
    max_total: int = 360,
    per_bucket_cap: int = 7,
    per_city_cap: int = 32,
) -> list[dict[str, Any]]:
    buckets: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    seen_codes: set[str] = set()
    seen_names: set[tuple[str, str]] = set()
    scanned_target_country = 0

    # Stop early once every (city, star) bucket has plenty of clean rows
    total_buckets = len(TARGET_MARKETS) * 5

    for row in iter_source_rows(source_dir, source_zip):
        scanned_target_country += 1
        cc = row.get("countyCode", "").strip().upper()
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
            if all(len(buckets[(c, s)]) >= per_bucket_cap for _, c, _, _ in TARGET_MARKETS for s in range(1, 6)):
                break
            continue

        coords = parse_map_coords(row.get("Map", ""))
        if coords is None:
            continue

        hotel_name = strip_html(row.get("HotelName", ""), max_len=90)
        raw_code = row.get("HotelCode", "").strip()
        address = strip_html(row.get("Address", ""), max_len=140)
        if not hotel_name or not raw_code or not address:
            continue

        hotel_code = f"KGL_{raw_code}"
        name_key = (canon_city.lower(), hotel_name.lower())
        if hotel_code in seen_codes or name_key in seen_names:
            continue

        raw_fac = strip_html(row.get("HotelFacilities", ""), max_len=240)
        fac_flags = parse_facilities_flags(raw_fac)
        # Ensure food flag is reasonable for 3★–5★ hotels if facilities text is sparse
        if not fac_flags["food"] and rating >= 3:
            fac_flags["food"] = True

        attractions = extract_attractions(row.get("Attractions", ""), canon_city)
        desc = strip_html(row.get("Description", ""), max_len=180)
        mandal = raw_city.split(",")[0].strip() or canon_city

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
                "facilities_text": raw_fac[:160],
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

    # Round-robin across star levels 1..5 and cities for balanced coverage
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
                "source": "Kaggle TBO Hotels Dataset (curated real-world subset)",
                "data_source": "KAGGLE_TBO_CURATED",
                "count": len(curated),
                "scanned_target_country_rows": scanned_target_country,
                "hotels": curated,
            },
            out,
            indent=2,
            ensure_ascii=False,
        )

    size_bytes = output_json.stat().st_size
    print(f"Scanned {scanned_target_country:,} rows in IN/AE/SG.")
    print(f"Curated {len(curated)} clean hotels -> {output_json} ({size_bytes:,} bytes / {size_bytes/1024:.1f} KB)")
    if size_bytes >= 1_000_000:
        raise RuntimeError(f"Curated JSON exceeded 1 MB ({size_bytes} bytes)!")

    by_city = Counter(h["city_name"] for h in curated)
    by_star = Counter(h["star_rating"] for h in curated)
    print("\nCounts by City:")
    for city, cnt in sorted(by_city.items()):
        print(f"  {city:14s}: {cnt}")
    print("\nCounts by Star Rating:")
    for star in range(1, 6):
        print(f"  {star}★ : {by_star.get(star, 0)}")

    return curated


def main() -> None:
    parser = argparse.ArgumentParser(description="Stream & curate Kaggle TBO hotels into data/kaggle_hotels_curated.json")
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR)
    parser.add_argument("--source-zip", type=Path, default=DEFAULT_SOURCE_ZIP)
    parser.add_argument("--output-json", type=Path, default=DEFAULT_OUTPUT_JSON)
    parser.add_argument("--max-total", type=int, default=360)
    args = parser.parse_args()

    run_etl(
        source_dir=args.source_dir,
        source_zip=args.source_zip,
        output_json=args.output_json,
        max_total=args.max_total,
    )

    # Also load into active local SQLite catalog (keeping all 70 existing seeded hotels intact)
    sys.path.insert(0, str(REPO_ROOT / "src"))
    from routeiq.db import DEFAULT_DB_PATH, init_db  # noqa: E402

    total_db = init_db(
        REPO_ROOT / DEFAULT_DB_PATH,
        include_india_extended=True,
        include_kaggle_curated=True,
    )
    print(f"\nActive SQLite catalog (`routeiq.db`) total hotels: {total_db}")


if __name__ == "__main__":
    main()
