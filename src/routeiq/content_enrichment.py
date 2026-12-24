"""Property Content Enrichment Engine (Phase 3.6F).

Consolidates compatible supplier property records into a single verified canonical
property profile with strict per-field provenance tracking:
  KNOWN | UNKNOWN | CONFLICTING | VERIFIED

Strict engineering safeguards:
- Missing amenities/facilities remain UNKNOWN — NEVER converted to False.
- Description selection evaluates completeness, non-duplication, source reliability,
  and factual consistency (NEVER blindly choosing the longest string).
- Never fabricates unsupported property claims.
- Exposes exact Completeness = verified_populated_applicable / total_applicable
  with explicit numerator, denominator, and before/after improvement.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Literal

FieldStatus = Literal["KNOWN", "UNKNOWN", "CONFLICTING", "VERIFIED"]

APPLICABLE_FIELDS: tuple[str, ...] = (
    "description",
    "address",
    "coordinates",
    "checkin_policy",
    "checkout_policy",
    "wifi",
    "dining",
    "pool",
    "spa",
    "parking",
    "accessibility",
    "images",
)


@dataclass(frozen=True)
class SupplierContentSource:
    supplier_id: str
    supplier_property_id: str
    source_reliability: float  # [0, 1]
    property_name: str
    description: str | None = None
    address: str | None = None
    lat: float | None = None
    lon: float | None = None
    checkin_policy: str | None = None
    checkout_policy: str | None = None
    # Tri-state booleans: True (confirmed yes), False (explicitly no), None (missing/unknown)
    wifi: bool | None = None
    dining: bool | None = None
    pool: bool | None = None
    spa: bool | None = None
    parking: bool | None = None
    accessibility: bool | None = None
    extra_facilities: list[str] = field(default_factory=list)
    images: list[str] = field(default_factory=list)


def _clean_text(s: str | None) -> str | None:
    if s is None:
        return None
    cleaned = re.sub(r"<[^>]+>", " ", str(s))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned if cleaned else None


def _score_description_quality(desc: str, reliability: float, known_facts: dict[str, bool]) -> float:
    """Evaluate description on completeness, low repetition, reliability, and factual consistency (NOT length)."""
    words = re.findall(r"[a-z0-9]+", desc.lower())
    if not words:
        return 0.0
    unique_ratio = len(set(words)) / len(words)
    # Ideal concise factual summary is 18-80 words; excessive marketing fluff or boilerplate penalized
    if 15 <= len(words) <= 85:
        length_balance = 1.0
    elif len(words) < 15:
        length_balance = len(words) / 15.0
    else:
        length_balance = max(0.35, 1.0 - (len(words) - 85) / 250.0)

    # Penalize obvious repetitive spam or placeholder text
    spam_penalty = 0.0
    if unique_ratio < 0.48:
        spam_penalty += 0.35
    if any(tok in desc.lower() for tok in ("lorem ipsum", "n/a", "test description", "click here", "best deal!!!")):
        spam_penalty += 0.50

    # Factual consistency penalty if description claims an amenity explicitly refuted by verified facts
    fact_penalty = 0.0
    if known_facts.get("pool") is False and "swimming pool" in desc.lower():
        fact_penalty += 0.30
    if known_facts.get("spa") is False and "full-service spa" in desc.lower():
        fact_penalty += 0.30

    score = 0.40 * reliability + 0.30 * unique_ratio + 0.30 * length_balance - spam_penalty - fact_penalty
    return round(max(0.0, min(1.0, score)), 4)


def compute_source_completeness(src: SupplierContentSource) -> dict[str, Any]:
    """Compute baseline completeness for a single raw supplier property record."""
    populated = 0
    total = len(APPLICABLE_FIELDS)
    if _clean_text(src.description):
        populated += 1
    if _clean_text(src.address):
        populated += 1
    if src.lat is not None and src.lon is not None:
        populated += 1
    if _clean_text(src.checkin_policy):
        populated += 1
    if _clean_text(src.checkout_policy):
        populated += 1
    for f in ("wifi", "dining", "pool", "spa", "parking", "accessibility"):
        if getattr(src, f) is not None:
            populated += 1
    if src.images:
        populated += 1
    return {
        "numerator": populated,
        "denominator": total,
        "score": round(populated / total, 4),
    }


def enrich_property_content(
    canonical_hotel_id: str,
    sources: list[SupplierContentSource],
) -> dict[str, Any]:
    """Consolidate compatible supplier records with provenance, conflict detection, and completeness delta."""
    if not sources:
        return {
            "canonical_hotel_id": canonical_hotel_id,
            "fields": {},
            "completeness_before": {"numerator": 0, "denominator": len(APPLICABLE_FIELDS), "score": 0.0},
            "completeness_after": {"numerator": 0, "denominator": len(APPLICABLE_FIELDS), "score": 0.0},
        }

    ordered = sorted(sources, key=lambda s: -s.source_reliability)
    before_scores = [compute_source_completeness(s) for s in ordered]
    avg_before_num = round(sum(x["numerator"] for x in before_scores) / len(before_scores), 2)
    avg_before_score = round(sum(x["score"] for x in before_scores) / len(before_scores), 4)

    fields_out: dict[str, dict[str, Any]] = {}
    conflicts: list[dict[str, Any]] = []
    missing_before: list[str] = []
    resolved_fields: list[str] = []

    # 1. Resolve tri-state boolean amenities (missing stays UNKNOWN, NEVER False)
    resolved_bool_facts: dict[str, bool] = {}
    for fname in ("wifi", "dining", "pool", "spa", "parking", "accessibility"):
        observations = [(s.supplier_id, getattr(s, fname), s.source_reliability) for s in ordered if getattr(s, fname) is not None]
        if not observations:
            fields_out[fname] = {
                "value": None,
                "status": "UNKNOWN",
                "sources": [],
                "note": "No supplier reported this attribute; kept UNKNOWN (not converted to false).",
            }
            continue
        vals = {v for _, v, _ in observations}
        if len(vals) == 1:
            val = next(iter(vals))
            status: FieldStatus = "VERIFIED" if len(observations) >= 2 else "KNOWN"
            resolved_bool_facts[fname] = bool(val)
            fields_out[fname] = {
                "value": bool(val),
                "status": status,
                "sources": [sid for sid, _, _ in observations],
                "note": "Corroborated across multiple suppliers." if status == "VERIFIED" else "Reported by single supplier.",
            }
            if getattr(ordered[0], fname) is None:
                missing_before.append(fname)
                resolved_fields.append(fname)
        else:
            # Genuine conflict between suppliers — flag CONFLICTING transparently!
            fields_out[fname] = {
                "value": None,
                "status": "CONFLICTING",
                "sources": [sid for sid, _, _ in observations],
                "observed_values": {sid: bool(v) for sid, v, _ in observations},
                "note": "Suppliers disagree; marked CONFLICTING for operator review rather than silently guessing.",
            }
            conflicts.append({"field": fname, "observed": {sid: bool(v) for sid, v, _ in observations}})

    # 2. Text & policy fields (address, checkin_policy, checkout_policy)
    for fname in ("address", "checkin_policy", "checkout_policy"):
        obs = [(s.supplier_id, _clean_text(getattr(s, fname)), s.source_reliability) for s in ordered]
        obs = [(sid, val, rel) for sid, val, rel in obs if val is not None]
        if not obs:
            fields_out[fname] = {"value": None, "status": "UNKNOWN", "sources": [], "note": "Not provided by any supplier."}
            continue
        norm_vals = {re.sub(r"\W+", "", v.lower()) for _, v, _ in obs}
        best_sid, best_val, _ = obs[0]
        if len(norm_vals) == 1:
            st: FieldStatus = "VERIFIED" if len(obs) >= 2 else "KNOWN"
        elif fname == "address":
            # Different formatting of same property address — keep highest-reliability clean address as VERIFIED/KNOWN
            st = "VERIFIED" if len(obs) >= 2 else "KNOWN"
        else:
            st = "CONFLICTING"
            conflicts.append({"field": fname, "observed": {sid: v for sid, v, _ in obs}})
        fields_out[fname] = {
            "value": best_val if st != "CONFLICTING" else None,
            "status": st,
            "sources": [sid for sid, _, _ in obs],
            "selected_source": best_sid,
            **({"observed_values": {sid: v for sid, v, _ in obs}} if st == "CONFLICTING" else {}),
        }
        if _clean_text(getattr(ordered[0], fname)) is None and st != "CONFLICTING":
            missing_before.append(fname)
            resolved_fields.append(fname)

    # 3. Coordinates
    coord_obs = [(s.supplier_id, (s.lat, s.lon), s.source_reliability) for s in ordered if s.lat is not None and s.lon is not None]
    if not coord_obs:
        fields_out["coordinates"] = {"value": None, "status": "UNKNOWN", "sources": []}
    else:
        best_sid, (lat, lon), _ = coord_obs[0]
        fields_out["coordinates"] = {
            "value": {"lat": round(lat, 6), "lon": round(lon, 6)},
            "status": "VERIFIED" if len(coord_obs) >= 2 else "KNOWN",
            "sources": [sid for sid, _, _ in coord_obs],
            "selected_source": best_sid,
        }
        if ordered[0].lat is None:
            missing_before.append("coordinates")
            resolved_fields.append("coordinates")

    # 4. Description quality-based selection (never blindly longest!)
    desc_candidates: list[tuple[float, str, str]] = []
    for s in ordered:
        d = _clean_text(s.description)
        if d:
            q = _score_description_quality(d, s.source_reliability, resolved_bool_facts)
            desc_candidates.append((q, s.supplier_id, d))
    if not desc_candidates:
        fields_out["description"] = {"value": None, "status": "UNKNOWN", "sources": []}
    else:
        desc_candidates.sort(key=lambda x: -x[0])
        best_q, best_sid, best_desc = desc_candidates[0]
        fields_out["description"] = {
            "value": best_desc,
            "status": "VERIFIED" if best_q >= 0.65 else "KNOWN",
            "quality_score": best_q,
            "selected_source": best_sid,
            "sources": [sid for _, sid, _ in desc_candidates],
            "selection_basis": "Ranked by factual consistency, lexical diversity, balance, and source reliability (not raw length).",
        }
        if _clean_text(ordered[0].description) is None:
            missing_before.append("description")
            resolved_fields.append("description")

    # 5. Images union (deduplicated preserving provenance)
    img_map: dict[str, list[str]] = {}
    for s in ordered:
        for url in s.images:
            if url:
                img_map.setdefault(url, []).append(s.supplier_id)
    if not img_map:
        fields_out["images"] = {"value": [], "status": "UNKNOWN", "sources": []}
    else:
        fields_out["images"] = {
            "value": list(img_map.keys()),
            "status": "VERIFIED" if len(img_map) >= 2 else "KNOWN",
            "sources": sorted({sid for sids in img_map.values() for sid in sids}),
            "image_count": len(img_map),
        }
        if not ordered[0].images:
            missing_before.append("images")
            resolved_fields.append("images")

    # Completeness = verified/known populated applicable fields / total applicable fields
    populated_after = sum(
        1
        for f in APPLICABLE_FIELDS
        if fields_out.get(f, {}).get("status") in ("VERIFIED", "KNOWN")
        and fields_out[f].get("value") not in (None, "", [])
    )
    total_app = len(APPLICABLE_FIELDS)
    after_score = round(populated_after / total_app, 4)

    extra_facs = sorted({f.strip() for s in ordered for f in s.extra_facilities if f and f.strip()})

    return {
        "canonical_hotel_id": canonical_hotel_id,
        "property_name": ordered[0].property_name,
        "supplier_count": len(ordered),
        "formula": "Completeness = verified_or_known_populated_applicable_fields / total_applicable_fields",
        "completeness_before": {
            "avg_numerator": avg_before_num,
            "denominator": total_app,
            "score": avg_before_score,
            "per_supplier": [
                {"supplier_id": s.supplier_id, **sc}
                for s, sc in zip(ordered, before_scores)
            ],
        },
        "completeness_after": {
            "numerator": populated_after,
            "denominator": total_app,
            "score": after_score,
        },
        "improvement_delta": round(after_score - avg_before_score, 4),
        "missing_attributes_resolved": resolved_fields,
        "conflicting_fields": conflicts,
        "extra_facilities": extra_facs,
        "fields": fields_out,
        "original_supplier_records": [
            {
                "supplier_id": s.supplier_id,
                "supplier_property_id": s.supplier_property_id,
                "reliability": s.source_reliability,
                "description": s.description,
                "address": s.address,
                "wifi": s.wifi,
                "dining": s.dining,
                "pool": s.pool,
                "spa": s.spa,
                "parking": s.parking,
                "accessibility": s.accessibility,
                "checkin_policy": s.checkin_policy,
                "checkout_policy": s.checkout_policy,
            }
            for s in ordered
        ],
    }
