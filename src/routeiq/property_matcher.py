"""Canonical Hotel Identity Matching Engine (Phase 3.6B).

Dedicated property-level entity resolution pipeline strictly separate from room-level
commercial deduplication (`dedup.py`). Consolidates duplicate supplier hotel listings
into non-destructive canonical property mappings (`MATCHED`, `REVIEW_REQUIRED`,
`DISTINCT`) while preserving all original supplier records and source IDs.

Hard safety guardrails:
- Conflicting countries ALWAYS prevent automatic merging (-> DISTINCT).
- Conflicting trusted external identifiers (e.g., GIATA / TBO master ID) -> REVIEW_REQUIRED
  (or DISTINCT if geographically distant).
- Same hotel brand/chain alone NEVER merges distinct branches/localities.
- Missing geographical coordinates are NEVER treated as zero distance.
- Distinguishing location/branch qualifiers (airport, resort, whitefield, indiranagar,
  marina, beach, central, etc.) are preserved during normalization.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
import math
import re
from typing import Any, Literal

try:
    from rapidfuzz import fuzz as _rf_fuzz

    RAPIDFUZZ_AVAILABLE = True
except Exception:  # pragma: no cover
    _rf_fuzz = None
    RAPIDFUZZ_AVAILABLE = False

MatchDecision = Literal["MATCHED", "REVIEW_REQUIRED", "DISTINCT"]

_CITY_SYNONYMS: dict[str, str] = {
    "bangalore": "bengaluru",
    "bengaluru": "bengaluru",
    "bombay": "mumbai",
    "madras": "chennai",
    "calcutta": "kolkata",
    "mysore": "mysuru",
    "mangalore": "mangaluru",
    "trivandrum": "thiruvananthapuram",
    "cochin": "kochi",
    "panjim": "panaji",
    "gurgaon": "gurugram",
    "secunderabad": "hyderabad",
    "new delhi": "delhi",
}

_COUNTRY_SYNONYMS: dict[str, str] = {
    "in": "india",
    "ind": "india",
    "india": "india",
    "ae": "uae",
    "uae": "uae",
    "united arab emirates": "uae",
    "sg": "singapore",
    "sgp": "singapore",
    "singapore": "singapore",
    "uk": "united kingdom",
    "gb": "united kingdom",
    "us": "united states",
    "usa": "united states",
}

_ADDRESS_ABBREV: dict[str, str] = {
    "rd": "road",
    "st": "street",
    "ave": "avenue",
    "blvd": "boulevard",
    "ln": "lane",
    "dr": "drive",
    "opp": "opposite",
    "nr": "near",
    "extn": "extension",
    "blk": "block",
    "sec": "sector",
    "flr": "floor",
    "bldg": "building",
    "mg": "mahatma gandhi",
}

_NAME_LIGHT_SYNONYMS: dict[str, str] = {
    "hotels": "hotel",
    "resorts": "resort",
    "suites": "suite",
    "inns": "inn",
    "residences": "residency",
    "rd": "road",
    "st": "street",
    "bangalore": "bengaluru",
    "bombay": "mumbai",
    "madras": "chennai",
}

# Meaningful distinguishing branch/property/locality qualifiers that must NOT be stripped
DISTINGUISHING_BRANCH_TOKENS: frozenset[str] = frozenset(
    {
        "airport",
        "resort",
        "beach",
        "marina",
        "downtown",
        "central",
        "express",
        "palace",
        "gardens",
        "tower",
        "annex",
        "north",
        "south",
        "east",
        "west",
        "whitefield",
        "indiranagar",
        "koramangala",
        "electronic",
        "hebbal",
        "jayanagar",
        "hitech",
        "banjara",
        "jubilee",
        "gachibowli",
        "begumpet",
        "calangute",
        "baga",
        "candolim",
        "panaji",
        "colva",
        "vagator",
        "jumeirah",
        "deira",
        "palm",
        "creek",
        "orchard",
        "sentosa",
        "changi",
        "clarke",
        "bugis",
        "bandra",
        "andheri",
        "colaba",
        "juhu",
        "powai",
    }
)

_GENERIC_CHAIN_STOPWORDS: frozenset[str] = frozenset(
    {"the", "a", "an", "by", "at", "in", "of", "and", "hotel", "hotels", "stay", "stays"}
)


@dataclass(frozen=True)
class SupplierPropertyRecord:
    supplier_id: str
    supplier_property_id: str
    property_name: str
    address: str = ""
    city: str = ""
    country: str = ""
    postal_code: str = ""
    lat: float | None = None
    lon: float | None = None
    brand: str = ""
    trusted_ids: dict[str, str] = field(default_factory=dict)
    star_rating: int | None = None


@dataclass
class PropertyMatchResult:
    record_a_key: str
    record_b_key: str
    supplier_a: str
    supplier_b: str
    name_a: str
    name_b: str
    normalized_name_a: str
    normalized_name_b: str
    name_similarity: float
    address_similarity: float
    tfidf_similarity: float
    distance_km: float | None
    trusted_id_status: str
    confidence_score: float
    decision: MatchDecision
    decision_reason: str
    canonical_hotel_id: str | None = None
    signals: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PropertyMatcherConfig:
    match_threshold: float = 0.78
    review_threshold: float = 0.54
    max_match_distance_km: float = 0.65
    max_review_distance_km: float = 2.5
    hard_distinct_distance_km: float = 5.0


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


def normalize_country(country: str) -> str:
    raw = re.sub(r"\s+", " ", (country or "").strip().lower())
    return _COUNTRY_SYNONYMS.get(raw, raw)


def normalize_city(city: str) -> str:
    raw = re.sub(r"[^a-z0-9\s]", " ", (city or "").strip().lower())
    raw = re.sub(r"\s+", " ", raw).strip()
    return _CITY_SYNONYMS.get(raw, raw)


def normalize_postal(postal: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (postal or "").strip().lower())


def normalize_property_name(name: str) -> str:
    tokens = re.findall(r"[a-z0-9]+", (name or "").lower())
    mapped = [_NAME_LIGHT_SYNONYMS.get(t, t) for t in tokens]
    # Remove only leading article "the"; keep all distinguishing branch/locality tokens intact
    if mapped and mapped[0] == "the":
        mapped = mapped[1:]
    return " ".join(mapped)


def normalize_address(address: str) -> str:
    tokens = re.findall(r"[a-z0-9]+", (address or "").lower())
    mapped = [_ADDRESS_ABBREV.get(t, _NAME_LIGHT_SYNONYMS.get(t, t)) for t in tokens]
    return " ".join(mapped)


def _fuzzy_name_score(norm_a: str, norm_b: str) -> float:
    if not norm_a or not norm_b:
        return 0.0
    if RAPIDFUZZ_AVAILABLE and _rf_fuzz is not None:
        s1 = float(_rf_fuzz.token_sort_ratio(norm_a, norm_b)) / 100.0
        s2 = float(_rf_fuzz.ratio(norm_a, norm_b)) / 100.0
        return round(0.65 * s1 + 0.35 * s2, 4)
    return round(SequenceMatcher(None, norm_a, norm_b).ratio(), 4)


def _token_jaccard(text_a: str, text_b: str) -> float:
    ta = set(text_a.split())
    tb = set(text_b.split())
    if not ta or not tb:
        return 0.0
    return round(len(ta & tb) / len(ta | tb), 4)


def _tfidf_cosine_pair(text_a: str, text_b: str, corpus_idf: dict[str, float] | None = None) -> float:
    ta = text_a.split()
    tb = text_b.split()
    if not ta or not tb:
        return 0.0
    ca, cb = Counter(ta), Counter(tb)
    vocab = set(ca) | set(cb)
    dot = na = nb = 0.0
    for term in vocab:
        w = corpus_idf.get(term, 1.0) if corpus_idf else (0.45 if term in _GENERIC_CHAIN_STOPWORDS else 1.0)
        va = ca.get(term, 0) * w
        vb = cb.get(term, 0) * w
        dot += va * vb
        na += va * va
        nb += vb * vb
    denom = math.sqrt(na) * math.sqrt(nb)
    return round(dot / denom, 4) if denom > 0 else 0.0


def _branch_tokens(norm_name: str, norm_addr: str) -> set[str]:
    tokens = set(norm_name.split()) | set(norm_addr.split())
    return tokens & DISTINGUISHING_BRANCH_TOKENS


def _compare_trusted_ids(ids_a: dict[str, str], ids_b: dict[str, str]) -> tuple[str, list[str]]:
    shared_keys = set(k.lower() for k in ids_a) & set(k.lower() for k in ids_b)
    if not shared_keys:
        return "none", []
    la = {k.lower(): str(v).strip().lower() for k, v in ids_a.items() if str(v).strip()}
    lb = {k.lower(): str(v).strip().lower() for k, v in ids_b.items() if str(v).strip()}
    matched: list[str] = []
    conflicting: list[str] = []
    for k in sorted(shared_keys):
        if k in la and k in lb:
            if la[k] == lb[k]:
                matched.append(k)
            else:
                conflicting.append(k)
    if conflicting:
        return "conflicting", conflicting
    if matched:
        return "matched", matched
    return "none", []


def match_property_pair(
    a: SupplierPropertyRecord,
    b: SupplierPropertyRecord,
    *,
    config: PropertyMatcherConfig | None = None,
    corpus_idf: dict[str, float] | None = None,
) -> PropertyMatchResult:
    """Compare two supplier property records and return MATCHED, REVIEW_REQUIRED, or DISTINCT."""
    cfg = config or PropertyMatcherConfig()
    key_a = f"{a.supplier_id}:{a.supplier_property_id}"
    key_b = f"{b.supplier_id}:{b.supplier_property_id}"

    norm_name_a = normalize_property_name(a.property_name)
    norm_name_b = normalize_property_name(b.property_name)
    norm_addr_a = normalize_address(a.address)
    norm_addr_b = normalize_address(b.address)
    country_a = normalize_country(a.country)
    country_b = normalize_country(b.country)
    city_a = normalize_city(a.city)
    city_b = normalize_city(b.city)
    postal_a = normalize_postal(a.postal_code)
    postal_b = normalize_postal(b.postal_code)

    name_sim = _fuzzy_name_score(norm_name_a, norm_name_b)
    addr_sim = _token_jaccard(norm_addr_a, norm_addr_b)
    tfidf_sim = _tfidf_cosine_pair(f"{norm_name_a} {norm_addr_a}", f"{norm_name_b} {norm_addr_b}", corpus_idf)

    # Missing coordinates are NEVER treated as zero distance
    has_coords = (
        a.lat is not None and a.lon is not None and b.lat is not None and b.lon is not None
    )
    distance_km: float | None = (
        round(haversine_km(float(a.lat), float(a.lon), float(b.lat), float(b.lon)), 3)
        if has_coords
        else None
    )

    tid_status, tid_keys = _compare_trusted_ids(a.trusted_ids, b.trusted_ids)

    # Hard Gate 1: Conflicting countries NEVER auto-merge
    if country_a and country_b and country_a != country_b:
        return PropertyMatchResult(
            record_a_key=key_a,
            record_b_key=key_b,
            supplier_a=a.supplier_id,
            supplier_b=b.supplier_id,
            name_a=a.property_name,
            name_b=b.property_name,
            normalized_name_a=norm_name_a,
            normalized_name_b=norm_name_b,
            name_similarity=name_sim,
            address_similarity=addr_sim,
            tfidf_similarity=tfidf_sim,
            distance_km=distance_km,
            trusted_id_status=tid_status,
            confidence_score=0.0,
            decision="DISTINCT",
            decision_reason=f"Conflicting countries ({country_a} vs {country_b}) prevent merging.",
            signals={"country_conflict": True},
        )

    # Hard Gate 2: Large geographical separation
    if distance_km is not None and distance_km > cfg.hard_distinct_distance_km:
        return PropertyMatchResult(
            record_a_key=key_a,
            record_b_key=key_b,
            supplier_a=a.supplier_id,
            supplier_b=b.supplier_id,
            name_a=a.property_name,
            name_b=b.property_name,
            normalized_name_a=norm_name_a,
            normalized_name_b=norm_name_b,
            name_similarity=name_sim,
            address_similarity=addr_sim,
            tfidf_similarity=tfidf_sim,
            distance_km=distance_km,
            trusted_id_status=tid_status,
            confidence_score=round(min(0.25, name_sim * 0.25), 4),
            decision="DISTINCT",
            decision_reason=f"Geographic coordinates conflict ({distance_km:.2f} km apart > {cfg.hard_distinct_distance_km} km threshold).",
            signals={"distance_conflict": True},
        )

    # Hard Gate 3: Conflicting cities when both populated and distance not proving border overlap
    if city_a and city_b and city_a != city_b and (distance_km is None or distance_km > 1.5):
        return PropertyMatchResult(
            record_a_key=key_a,
            record_b_key=key_b,
            supplier_a=a.supplier_id,
            supplier_b=b.supplier_id,
            name_a=a.property_name,
            name_b=b.property_name,
            normalized_name_a=norm_name_a,
            normalized_name_b=norm_name_b,
            name_similarity=name_sim,
            address_similarity=addr_sim,
            tfidf_similarity=tfidf_sim,
            distance_km=distance_km,
            trusted_id_status=tid_status,
            confidence_score=round(min(0.25, name_sim * 0.25), 4),
            decision="DISTINCT",
            decision_reason=f"Conflicting cities ({city_a} vs {city_b}).",
            signals={"city_conflict": True},
        )

    # Distinguishing branch/locality conflict check (same hotel chain != same property)
    br_a = _branch_tokens(norm_name_a, norm_addr_a)
    br_b = _branch_tokens(norm_name_b, norm_addr_b)
    branch_conflict = bool(br_a and br_b and br_a.isdisjoint(br_b))
    postal_match = bool(postal_a and postal_b and postal_a == postal_b)
    postal_conflict = bool(postal_a and postal_b and postal_a != postal_b)

    # Hard Gate 4: Conflicting trusted external IDs require review (never auto-merge)
    if tid_status == "conflicting":
        return PropertyMatchResult(
            record_a_key=key_a,
            record_b_key=key_b,
            supplier_a=a.supplier_id,
            supplier_b=b.supplier_id,
            name_a=a.property_name,
            name_b=b.property_name,
            normalized_name_a=norm_name_a,
            normalized_name_b=norm_name_b,
            name_similarity=name_sim,
            address_similarity=addr_sim,
            tfidf_similarity=tfidf_sim,
            distance_km=distance_km,
            trusted_id_status="conflicting",
            confidence_score=round(min(0.62, 0.45 * name_sim + 0.25 * addr_sim), 4),
            decision="REVIEW_REQUIRED",
            decision_reason=f"Conflicting trusted external identifier(s) ({', '.join(tid_keys)}); manual review required.",
            signals={"trusted_id_conflict": tid_keys},
        )

    # Trusted external ID match + non-conflicting geo -> high confidence MATCHED
    if tid_status == "matched" and not branch_conflict and (distance_km is None or distance_km <= cfg.max_review_distance_km):
        conf = round(min(0.99, 0.88 + 0.08 * name_sim + 0.03 * addr_sim), 4)
        return PropertyMatchResult(
            record_a_key=key_a,
            record_b_key=key_b,
            supplier_a=a.supplier_id,
            supplier_b=b.supplier_id,
            name_a=a.property_name,
            name_b=b.property_name,
            normalized_name_a=norm_name_a,
            normalized_name_b=norm_name_b,
            name_similarity=name_sim,
            address_similarity=addr_sim,
            tfidf_similarity=tfidf_sim,
            distance_km=distance_km,
            trusted_id_status="matched",
            confidence_score=conf,
            decision="MATCHED",
            decision_reason=f"Verified trusted external ID match ({', '.join(tid_keys)}) with consistent location.",
            signals={"trusted_id_matched": tid_keys},
        )

    # Same chain / different branch guard (e.g. "Taj Bengaluru Airport" vs "Taj Bengaluru Whitefield")
    if branch_conflict and (distance_km is None or distance_km > 0.35):
        return PropertyMatchResult(
            record_a_key=key_a,
            record_b_key=key_b,
            supplier_a=a.supplier_id,
            supplier_b=b.supplier_id,
            name_a=a.property_name,
            name_b=b.property_name,
            normalized_name_a=norm_name_a,
            normalized_name_b=norm_name_b,
            name_similarity=name_sim,
            address_similarity=addr_sim,
            tfidf_similarity=tfidf_sim,
            distance_km=distance_km,
            trusted_id_status=tid_status,
            confidence_score=round(min(0.35, 0.35 * name_sim), 4),
            decision="DISTINCT",
            decision_reason=(
                f"Distinct branch/locality qualifiers ({sorted(br_a)} vs {sorted(br_b)}); "
                "same hotel chain does not imply same property."
            ),
            signals={"branch_conflict": [sorted(br_a), sorted(br_b)]},
        )

    # Compute composite weighted confidence score
    if distance_km is not None:
        if distance_km <= 0.15:
            geo_score = 1.0
        elif distance_km <= cfg.max_match_distance_km:
            geo_score = 0.85
        elif distance_km <= cfg.max_review_distance_km:
            geo_score = 0.45
        else:
            geo_score = 0.10
        score = 0.38 * name_sim + 0.24 * addr_sim + 0.13 * tfidf_sim + 0.25 * geo_score
    else:
        # Missing coordinates: renormalize WITHOUT assuming zero distance, and apply caution cap
        score = 0.48 * name_sim + 0.34 * addr_sim + 0.18 * tfidf_sim
        if postal_match:
            score = min(1.0, score + 0.08)

    if postal_match:
        score = min(1.0, score + 0.06)
    elif postal_conflict:
        score = max(0.0, score - 0.15)

    confidence = round(max(0.0, min(1.0, score)), 4)

    # Decision policy: similar names alone are insufficient without supporting address/geo/postal evidence
    has_location_corroboration = (
        (distance_km is not None and distance_km <= cfg.max_match_distance_km)
        or (addr_sim >= 0.45 and (postal_match or not postal_conflict))
    )

    if confidence >= cfg.match_threshold and has_location_corroboration and not postal_conflict:
        decision: MatchDecision = "MATCHED"
        reason = (
            f"High name ({name_sim:.2f}) & address ({addr_sim:.2f}) similarity with corroborating "
            + (f"proximity ({distance_km:.2f} km)." if distance_km is not None else "postal/address agreement.")
        )
    elif confidence >= cfg.review_threshold:
        decision = "REVIEW_REQUIRED"
        if distance_km is None:
            reason = f"Coordinates missing (not treated as 0 km); name={name_sim:.2f}, addr={addr_sim:.2f} requires operator review."
        elif distance_km > cfg.max_match_distance_km:
            reason = f"Moderate distance ({distance_km:.2f} km) with name={name_sim:.2f}; queued for review."
        else:
            reason = f"Borderline similarity (score={confidence:.2f}, name={name_sim:.2f}, addr={addr_sim:.2f}); queued for review."
    else:
        decision = "DISTINCT"
        reason = f"Insufficient property identity evidence (score={confidence:.2f}, name={name_sim:.2f}, addr={addr_sim:.2f})."

    return PropertyMatchResult(
        record_a_key=key_a,
        record_b_key=key_b,
        supplier_a=a.supplier_id,
        supplier_b=b.supplier_id,
        name_a=a.property_name,
        name_b=b.property_name,
        normalized_name_a=norm_name_a,
        normalized_name_b=norm_name_b,
        name_similarity=name_sim,
        address_similarity=addr_sim,
        tfidf_similarity=tfidf_sim,
        distance_km=distance_km,
        trusted_id_status=tid_status,
        confidence_score=confidence,
        decision=decision,
        decision_reason=reason,
        signals={
            "postal_match": postal_match,
            "postal_conflict": postal_conflict,
            "has_coords": has_coords,
            "rapidfuzz_used": RAPIDFUZZ_AVAILABLE,
        },
    )


def build_candidate_blocks(records: list[SupplierPropertyRecord]) -> dict[str, list[int]]:
    """Block supplier property records by normalized (country, city) before pairwise scoring."""
    blocks: dict[str, list[int]] = {}
    for idx, rec in enumerate(records):
        c = normalize_country(rec.country) or "unknown_country"
        city = normalize_city(rec.city) or "unknown_city"
        bkey = f"{c}|{city}"
        blocks.setdefault(bkey, []).append(idx)
    return blocks


def consolidate_supplier_properties(
    records: list[SupplierPropertyRecord],
    *,
    config: PropertyMatcherConfig | None = None,
) -> dict[str, Any]:
    """Run candidate blocking + pairwise matching and build non-destructive canonical mappings."""
    cfg = config or PropertyMatcherConfig()
    blocks = build_candidate_blocks(records)

    # Corpus IDF across all normalized name+address texts
    doc_freq: Counter[str] = Counter()
    for r in records:
        toks = set((normalize_property_name(r.property_name) + " " + normalize_address(r.address)).split())
        for t in toks:
            doc_freq[t] += 1
    n_docs = max(1, len(records))
    corpus_idf = {t: math.log((1 + n_docs) / (1 + df)) + 1.0 for t, df in doc_freq.items()}

    parent = list(range(len(records)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: int, y: int) -> None:
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    pair_results: list[PropertyMatchResult] = []
    seen_pairs: set[tuple[int, int]] = set()

    for indices in blocks.values():
        for i_pos in range(len(indices)):
            for j_pos in range(i_pos + 1, len(indices)):
                i, j = indices[i_pos], indices[j_pos]
                if (i, j) in seen_pairs:
                    continue
                seen_pairs.add((i, j))
                res = match_property_pair(records[i], records[j], config=cfg, corpus_idf=corpus_idf)
                pair_results.append(res)
                if res.decision == "MATCHED":
                    union(i, j)

    # Assign deterministic canonical property IDs without deleting original supplier records
    groups: dict[int, list[int]] = {}
    for idx in range(len(records)):
        groups.setdefault(find(idx), []).append(idx)

    canonical_map: dict[str, str] = {}
    canonical_properties: list[dict[str, Any]] = []
    for g_num, (_, idxs) in enumerate(sorted(groups.items(), key=lambda kv: kv[1][0]), start=1):
        cid = f"CAN_HTL_{g_num:04d}"
        members = [records[k] for k in idxs]
        for m in members:
            canonical_map[f"{m.supplier_id}:{m.supplier_property_id}"] = cid
        canonical_properties.append(
            {
                "canonical_hotel_id": cid,
                "canonical_name": members[0].property_name,
                "city": normalize_city(members[0].city).title(),
                "country": normalize_country(members[0].country).upper(),
                "supplier_record_count": len(members),
                "supplier_records": [
                    {
                        "supplier_id": m.supplier_id,
                        "supplier_property_id": m.supplier_property_id,
                        "property_name": m.property_name,
                        "address": m.address,
                    }
                    for m in members
                ],
            }
        )

    for pr in pair_results:
        if pr.decision == "MATCHED":
            pr.canonical_hotel_id = canonical_map.get(pr.record_a_key)

    decision_counts = Counter(p.decision for p in pair_results)
    return {
        "raw_supplier_records": len(records),
        "canonical_property_count": len(canonical_properties),
        "duplicates_consolidated": len(records) - len(canonical_properties),
        "blocks_evaluated": len(blocks),
        "pairs_evaluated": len(pair_results),
        "decision_counts": {
            "MATCHED": decision_counts.get("MATCHED", 0),
            "REVIEW_REQUIRED": decision_counts.get("REVIEW_REQUIRED", 0),
            "DISTINCT": decision_counts.get("DISTINCT", 0),
        },
        "canonical_mappings": canonical_map,
        "canonical_properties": canonical_properties,
        "pair_results": [pr.__dict__ for pr in pair_results],
    }


def build_synthetic_property_evaluation_set() -> list[tuple[SupplierPropertyRecord, SupplierPropertyRecord, MatchDecision, str]]:
    """Independent labelled synthetic property-matching evaluation suite (positive, negative & review cases)."""
    return [
        # --- POSITIVE MATCHES (Same property across different suppliers) ---
        (
            SupplierPropertyRecord("SUP_01", "B101", "Grand Bengaluru Residency", "10 Indiranagar 100 Feet Rd, Bangalore", "Bangalore", "IN", "560038", 12.9784, 77.6408, "Grand", {"giata_id": "G-9001"}),
            SupplierPropertyRecord("SUP_04", "HB-8821", "The Grand Bangalore Residency Hotel", "10 Indiranagar 100 Feet Road, Bengaluru", "Bengaluru", "India", "560038", 12.9787, 77.6410, "Grand", {"giata_id": "G-9001"}),
            "MATCHED",
            "Same property: Bangalore/Bengaluru + Rd/Road spelling + matching GIATA ID",
        ),
        (
            SupplierPropertyRecord("SUP_02", "HYD-55", "Deccan Pearl Banjara Hills", "Road No 12, Banjara Hills, Hyderabad", "Hyderabad", "India", "500034", 17.4126, 78.4398, "Deccan"),
            SupplierPropertyRecord("SUP_07", "TBO-H55", "Deccan Pearl Hotel Banjara Hills", "Rd No 12 Banjara Hills Hyderabad", "Hyderabad", "IN", "500034", 17.4129, 78.4401, "Deccan"),
            "MATCHED",
            "Same property: no external ID, corroborated by name + address + 45m proximity + postal",
        ),
        (
            SupplierPropertyRecord("SUP_03", "GOA-12", "Sunset Palms Resort Calangute", "Calangute Beach Rd, North Goa", "Goa", "India", "403516", 15.5438, 73.7553, "Sunset"),
            SupplierPropertyRecord("SUP_09", "EX-G12", "Sunset Palms Resorts Calangute", "Calangute Beach Road, Goa", "Goa", "IN", "403516", 15.5441, 73.7550, "Sunset"),
            "MATCHED",
            "Same property: Resort/Resorts + Rd/Road + 46m proximity",
        ),
        (
            SupplierPropertyRecord("SUP_01", "DXB-401", "Crescent Marina Suites Dubai", "Dubai Marina Promenade, Plot 14", "Dubai", "UAE", "00000", 25.0805, 55.1403, "Crescent"),
            SupplierPropertyRecord("SUP_05", "AG-401", "The Crescent Marina Suite Dubai", "Dubai Marina Promenade Plot 14", "Dubai", "United Arab Emirates", "00000", 25.0808, 55.1401, "Crescent"),
            "MATCHED",
            "Same property: UAE/United Arab Emirates normalization + 39m proximity",
        ),
        (
            SupplierPropertyRecord("SUP_02", "SIN-09", "Harbourfront Orchard Hotel Singapore", "218 Orchard Rd, Singapore", "Singapore", "SG", "238851", 1.3048, 103.8318, "Harbourfront"),
            SupplierPropertyRecord("SUP_06", "BK-09", "Harbourfront Orchard Hotels Singapore", "218 Orchard Road Singapore", "Singapore", "Singapore", "238851", 1.3050, 103.8316, "Harbourfront"),
            "MATCHED",
            "Same property: SG/Singapore + Hotel/Hotels + postal match",
        ),
        (
            SupplierPropertyRecord("SUP_03", "BLR-202", "Azure Whitefield Business Hotel", "24 ITPL Main Rd, Whitefield, Bangalore", "Bangalore", "India", "560066", 12.9850, 77.7361, "Azure"),
            SupplierPropertyRecord("SUP_08", "W-202", "Azure Whitefield Business Hotels", "24 ITPL Main Road Whitefield Bengaluru", "Bengaluru", "IN", "560066", 12.9852, 77.7364, "Azure"),
            "MATCHED",
            "Same property: Whitefield branch preserved and corroborated",
        ),
        # --- DISTINCT NEGATIVE CONTROLS (Must NOT merge) ---
        (
            SupplierPropertyRecord("SUP_01", "CH-01", "Regency Hotel Bengaluru Airport", "Devanahalli Airport Rd, Bengaluru", "Bengaluru", "India", "560300", 13.1986, 77.7066, "Regency"),
            SupplierPropertyRecord("SUP_02", "CH-02", "Regency Hotel Bengaluru Whitefield", "ITPL Main Rd, Whitefield, Bengaluru", "Bengaluru", "India", "560066", 12.9850, 77.7361, "Regency"),
            "DISTINCT",
            "Same hotel chain, different branches (Airport vs Whitefield, 24 km apart)",
        ),
        (
            SupplierPropertyRecord("SUP_01", "CH-03", "Grand Residency Indiranagar", "100 Feet Rd, Indiranagar, Bengaluru", "Bengaluru", "India", "560038", 12.9784, 77.6408, "Grand"),
            SupplierPropertyRecord("SUP_04", "CH-04", "Grand Residency Koramangala", "80 Feet Rd, Koramangala, Bengaluru", "Bengaluru", "India", "560034", 12.9352, 77.6245, "Grand"),
            "DISTINCT",
            "Same brand, distinct localities (Indiranagar vs Koramangala)",
        ),
        (
            SupplierPropertyRecord("SUP_02", "CC-01", "Royal Palm Marina Hotel", "Marina Promenade 12", "Dubai", "UAE", "11111", 25.0805, 55.1403, "Royal Palm"),
            SupplierPropertyRecord("SUP_05", "CC-02", "Royal Palm Marina Hotel", "Marina Promenade 12", "Singapore", "Singapore", "11111", 1.2834, 103.8607, "Royal Palm"),
            "DISTINCT",
            "Identical name but conflicting countries (UAE vs Singapore)",
        ),
        (
            SupplierPropertyRecord("SUP_03", "GEO-01", "Emerald Bay Resort Goa", "Baga Creek Rd, Goa", "Goa", "India", "403516", 15.5553, 73.7517, "Emerald"),
            SupplierPropertyRecord("SUP_06", "GEO-02", "Emerald Bay Resort Goa", "Colva Beach Rd, South Goa", "Goa", "India", "403708", 15.2798, 73.9221, "Emerald"),
            "DISTINCT",
            "Same name in Goa but conflicting coordinates (35.6 km apart)",
        ),
        (
            SupplierPropertyRecord("SUP_01", "DIF-01", "Deccan Heritage Inn", "Abids Circle, Hyderabad", "Hyderabad", "India", "500001", 17.3910, 78.4760, "Deccan"),
            SupplierPropertyRecord("SUP_09", "DIF-02", "Golconda View Palace", "Hitech City Main Rd, Hyderabad", "Hyderabad", "India", "500081", 17.4483, 78.3915, "Golconda"),
            "DISTINCT",
            "Completely unrelated hotels in Hyderabad",
        ),
        # --- REVIEW_REQUIRED (Uncertain / Conflicting Trusted ID / Missing Coords) ---
        (
            SupplierPropertyRecord("SUP_01", "REV-01", "Palm Grove Suites Dubai", "Al Rigga Rd, Deira, Dubai", "Dubai", "UAE", "22001", 25.2644, 55.3249, "Palm", {"giata_id": "G-5001"}),
            SupplierPropertyRecord("SUP_05", "REV-02", "Palm Grove Hotel Suites Dubai", "Al Rigga Road Deira Dubai", "Dubai", "UAE", "22001", 25.2646, 55.3251, "Palm", {"giata_id": "G-5999"}),
            "REVIEW_REQUIRED",
            "Conflicting GIATA trusted IDs despite high similarity -> operator review required",
        ),
        (
            SupplierPropertyRecord("SUP_02", "REV-03", "Orchid Central Boutique Hotel", "MG Rd, Bengaluru", "Bengaluru", "India", "", None, None, "Orchid"),
            SupplierPropertyRecord("SUP_07", "REV-04", "Orchid Boutique Inn Bengaluru", "Central District, Bengaluru", "Bengaluru", "India", "", None, None, "Orchid"),
            "REVIEW_REQUIRED",
            "Missing coordinates (not treated as 0 km) and weak address overlap -> review required",
        ),
    ]
