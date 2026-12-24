"""Two-Stage Sightseeing Product Matching Engine (Phase 3.6C).

Stage A: Canonical Attraction Identity (destination + normalized attraction identity + geo).
Stage B: Commercial Experience Equivalence (strictly preserves entry vs guided, standard vs
premium/VIP/skip-the-line, shared vs private vs no transfer, meals vs no meals, normalized
duration in minutes, guide language, age restriction, refundability, cancellation deadline,
and payment terms).

Semantic similarity runs ONLY after all hard commercial distinctions match.
Unknown or missing commercial attributes NEVER silently merge.
"""

from __future__ import annotations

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

from routeiq.property_matcher import haversine_km, normalize_city

SightseeingDecision = Literal["MATCHED", "REVIEW_REQUIRED", "DISTINCT"]

_UNKNOWN_VALUES: frozenset[str] = frozenset({"", "unknown", "unspecified", "n/a", "na", "none", "null", "tbd"})

_TICKET_SYNONYMS: dict[str, str] = {
    "tkt": "ticket",
    "tkts": "ticket",
    "adm": "admission",
    "entry": "admission",
    "std": "standard",
    "gen": "standard",
    "general": "standard",
    "fasttrack": "skip_the_line",
    "fast-track": "skip_the_line",
    "skip-the-line": "skip_the_line",
    "express": "skip_the_line",
    "vip": "premium",
    "pvt": "private",
    "shr": "shared",
    "sic": "shared",
    "incl": "included",
    "excl": "excluded",
    "hrs": "hours",
    "hr": "hour",
    "mins": "minutes",
    "min": "minutes",
}


@dataclass(frozen=True)
class SightseeingOfferRecord:
    offer_id: str
    supplier_id: str
    attraction_id: str
    attraction_name: str
    destination: str
    activity_category: str
    product_title: str
    experience_variant: str = "standard"
    ticket_category: str = "adult"  # adult | child | family | combo
    access_type: str = "standard"  # standard | skip_the_line | premium | vip_lounge
    duration_raw: str | int = 120
    start_time_validity: str = "flexible"  # e.g. "09:00", "14:30", "flexible"
    transfer_included: bool | None = False
    transfer_type: str = "none"  # none | shared | private
    pickup_area: str = "none"
    meal_included: bool | None = False
    meal_type: str = "none"  # none | snacks | lunch | dinner | buffet
    guided: bool | None = False
    guide_language: str = "none"  # none | english | hindi | multilingual | audio
    activity_options: tuple[str, ...] = ()
    age_restriction: str = "all_ages"
    refundable: bool | None = True
    cancel_deadline_hrs: int | None = 24
    payment_terms: str | None = "pay_now"
    currency: str = "INR"
    total_price_minor: int = 0
    lat: float | None = None
    lon: float | None = None
    is_synthetic: bool = True


@dataclass
class SightseeingMatchResult:
    offer_a_id: str
    offer_b_id: str
    supplier_a: str
    supplier_b: str
    stage_a_same_attraction: bool
    stage_b_commercial_compatible: bool
    mismatched_fields: list[str]
    duration_a_minutes: int | None
    duration_b_minutes: int | None
    text_similarity: float
    decision: SightseeingDecision
    explanation: str
    canonical_group_key: str | None = None


def normalize_duration_minutes(raw: str | int | float | None) -> int | None:
    """Normalize duration expressions ('2 hours', '90 mins', 'full day', 'half day', 180) into minutes."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = int(round(raw))
        return val if val > 0 else None
    s = str(raw).strip().lower()
    if s in _UNKNOWN_VALUES:
        return None
    if "full day" in s or "full-day" in s or "fullday" in s:
        return 480
    if "half day" in s or "half-day" in s or "halfday" in s:
        return 240
    total = 0
    hr_m = re.search(r"(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours)\b", s)
    min_m = re.search(r"(\d+(?:\.\d+)?)\s*(?:m|min|mins|minute|minutes)\b", s)
    if hr_m:
        total += int(round(float(hr_m.group(1)) * 60))
    if min_m:
        total += int(round(float(min_m.group(1))))
    if total > 0:
        return total
    digits = re.fullmatch(r"\d+", s)
    if digits:
        return int(s)
    return None


def normalize_ticket_text(text: str) -> str:
    tokens = re.findall(r"[a-z0-9-]+", (text or "").lower())
    mapped = [_TICKET_SYNONYMS.get(t, t) for t in tokens]
    return " ".join(mapped)


def _norm_str(val: str | None) -> str | None:
    if val is None:
        return None
    s = str(val).strip().lower()
    if s in _UNKNOWN_VALUES:
        return None
    return _TICKET_SYNONYMS.get(s, s)


def _norm_optional_field(val: str | None) -> str:
    """For fields where 'none' is a valid commercial state (e.g. transfer_type='none', meal_type='none')."""
    if val is None:
        return "__unknown__"
    s = str(val).strip().lower()
    if s in {"", "unknown", "unspecified", "n/a", "na", "null", "tbd"}:
        return "__unknown__"
    return _TICKET_SYNONYMS.get(s, s)


def _fuzzy_sim(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if RAPIDFUZZ_AVAILABLE and _rf_fuzz is not None:
        return round(float(_rf_fuzz.token_sort_ratio(a, b)) / 100.0, 4)
    return round(SequenceMatcher(None, a, b).ratio(), 4)


def match_sightseeing_offers(
    a: SightseeingOfferRecord,
    b: SightseeingOfferRecord,
    *,
    duration_tolerance_min: int = 15,
    similarity_threshold: float = 0.62,
) -> SightseeingMatchResult:
    """Execute Stage A (attraction identity) followed strictly by Stage B (commercial equivalence)."""
    dur_a = normalize_duration_minutes(a.duration_raw)
    dur_b = normalize_duration_minutes(b.duration_raw)

    # ---- STAGE A: Canonical Attraction Identity ----
    dest_a = normalize_city(a.destination)
    dest_b = normalize_city(b.destination)
    if not dest_a or not dest_b or dest_a != dest_b:
        return SightseeingMatchResult(
            offer_a_id=a.offer_id,
            offer_b_id=b.offer_id,
            supplier_a=a.supplier_id,
            supplier_b=b.supplier_id,
            stage_a_same_attraction=False,
            stage_b_commercial_compatible=False,
            mismatched_fields=["destination"],
            duration_a_minutes=dur_a,
            duration_b_minutes=dur_b,
            text_similarity=0.0,
            decision="DISTINCT",
            explanation=f"Stage A failed: conflicting destinations ({dest_a or 'unknown'} vs {dest_b or 'unknown'}).",
        )

    att_id_match = bool(a.attraction_id and b.attraction_id and a.attraction_id.strip().lower() == b.attraction_id.strip().lower())
    att_name_sim = _fuzzy_sim(normalize_ticket_text(a.attraction_name), normalize_ticket_text(b.attraction_name))
    geo_ok = True
    if a.lat is not None and a.lon is not None and b.lat is not None and b.lon is not None:
        if haversine_km(a.lat, a.lon, b.lat, b.lon) > 2.5:
            geo_ok = False

    same_attraction = (att_id_match or att_name_sim >= 0.80) and geo_ok
    if not same_attraction:
        return SightseeingMatchResult(
            offer_a_id=a.offer_id,
            offer_b_id=b.offer_id,
            supplier_a=a.supplier_id,
            supplier_b=b.supplier_id,
            stage_a_same_attraction=False,
            stage_b_commercial_compatible=False,
            mismatched_fields=["attraction_identity"],
            duration_a_minutes=dur_a,
            duration_b_minutes=dur_b,
            text_similarity=att_name_sim,
            decision="DISTINCT",
            explanation=(
                f"Stage A failed: distinct attractions ('{a.attraction_name}' vs '{b.attraction_name}', "
                f"sim={att_name_sim:.2f}, geo_ok={geo_ok})."
            ),
        )

    # ---- STAGE B: Commercial Experience Equivalence ----
    mismatches: list[str] = []

    def _check_str(field_name: str, va: str | None, vb: str | None) -> None:
        na, nb = _norm_str(va), _norm_str(vb)
        if na is None or nb is None:
            mismatches.append(f"{field_name}_unknown")
        elif na != nb:
            mismatches.append(field_name)

    def _check_bool(field_name: str, va: bool | None, vb: bool | None) -> None:
        if va is None or vb is None:
            mismatches.append(f"{field_name}_unknown")
        elif bool(va) != bool(vb):
            mismatches.append(field_name)

    _check_str("activity_category", a.activity_category, b.activity_category)
    _check_str("experience_variant", a.experience_variant, b.experience_variant)
    _check_str("ticket_category", a.ticket_category, b.ticket_category)
    _check_str("access_type", a.access_type, b.access_type)
    _check_str("start_time_validity", a.start_time_validity, b.start_time_validity)
    _check_str("age_restriction", a.age_restriction, b.age_restriction)
    _check_str("payment_terms", a.payment_terms, b.payment_terms)
    _check_str("currency", a.currency, b.currency)

    _check_bool("transfer_included", a.transfer_included, b.transfer_included)
    _check_bool("meal_included", a.meal_included, b.meal_included)
    _check_bool("guided", a.guided, b.guided)
    _check_bool("refundable", a.refundable, b.refundable)

    # Transfer type & pickup area when transfer is included (or unknown)
    tt_a, tt_b = _norm_optional_field(a.transfer_type), _norm_optional_field(b.transfer_type)
    if tt_a == "__unknown__" or tt_b == "__unknown__":
        mismatches.append("transfer_type_unknown")
    elif tt_a != tt_b:
        mismatches.append("transfer_type")

    if a.transfer_included and b.transfer_included:
        pa, pb = _norm_optional_field(a.pickup_area), _norm_optional_field(b.pickup_area)
        if pa != pb:
            mismatches.append("pickup_area")

    # Meal type
    mt_a, mt_b = _norm_optional_field(a.meal_type), _norm_optional_field(b.meal_type)
    if mt_a == "__unknown__" or mt_b == "__unknown__":
        mismatches.append("meal_type_unknown")
    elif mt_a != mt_b:
        mismatches.append("meal_type")

    # Guide language (strictly distinguishes English vs Hindi vs Audio vs Self-guided)
    gl_a, gl_b = _norm_optional_field(a.guide_language), _norm_optional_field(b.guide_language)
    if gl_a == "__unknown__" or gl_b == "__unknown__":
        mismatches.append("guide_language_unknown")
    elif gl_a != gl_b:
        mismatches.append("guide_language")

    # Duration normalized in minutes
    if dur_a is None or dur_b is None:
        mismatches.append("duration_unknown")
    elif abs(dur_a - dur_b) > duration_tolerance_min:
        mismatches.append(f"duration_minutes({dur_a}m_vs_{dur_b}m)")

    # Cancellation deadline
    if a.cancel_deadline_hrs is None or b.cancel_deadline_hrs is None:
        mismatches.append("cancel_deadline_hrs_unknown")
    elif int(a.cancel_deadline_hrs) != int(b.cancel_deadline_hrs):
        mismatches.append("cancel_deadline_hrs")

    # Activity options set equivalence
    opt_a = tuple(sorted(_norm_str(x) or "" for x in a.activity_options if _norm_str(x)))
    opt_b = tuple(sorted(_norm_str(x) or "" for x in b.activity_options if _norm_str(x)))
    if opt_a != opt_b:
        mismatches.append("activity_options")

    if mismatches:
        return SightseeingMatchResult(
            offer_a_id=a.offer_id,
            offer_b_id=b.offer_id,
            supplier_a=a.supplier_id,
            supplier_b=b.supplier_id,
            stage_a_same_attraction=True,
            stage_b_commercial_compatible=False,
            mismatched_fields=mismatches,
            duration_a_minutes=dur_a,
            duration_b_minutes=dur_b,
            text_similarity=0.0,
            decision="DISTINCT",
            explanation=(
                f"Same attraction ({a.attraction_name}), separated by commercial guard(s): "
                f"{', '.join(mismatches)}."
            ),
        )

    # Semantic / lexical similarity ONLY after all Stage A & Stage B checks pass
    t_a = normalize_ticket_text(a.product_title)
    t_b = normalize_ticket_text(b.product_title)
    sim = _fuzzy_sim(t_a, t_b)

    if sim >= similarity_threshold:
        group_key = (
            f"{a.attraction_id}|{a.access_type}|{a.transfer_type}|{a.meal_type}|"
            f"{'guided' if a.guided else 'self'}|{a.guide_language}|{dur_a}m|"
            f"{'ref' if a.refundable else 'nonref'}|{a.payment_terms}"
        )
        return SightseeingMatchResult(
            offer_a_id=a.offer_id,
            offer_b_id=b.offer_id,
            supplier_a=a.supplier_id,
            supplier_b=b.supplier_id,
            stage_a_same_attraction=True,
            stage_b_commercial_compatible=True,
            mismatched_fields=[],
            duration_a_minutes=dur_a,
            duration_b_minutes=dur_b,
            text_similarity=sim,
            decision="MATCHED",
            explanation=(
                f"Equivalent sightseeing experience: identical attraction, commercial terms, "
                f"duration ({dur_a} min), access ({a.access_type}), transfer ({a.transfer_type}), "
                f"and title similarity {sim:.2f}."
            ),
            canonical_group_key=group_key,
        )

    return SightseeingMatchResult(
        offer_a_id=a.offer_id,
        offer_b_id=b.offer_id,
        supplier_a=a.supplier_id,
        supplier_b=b.supplier_id,
        stage_a_same_attraction=True,
        stage_b_commercial_compatible=True,
        mismatched_fields=[],
        duration_a_minutes=dur_a,
        duration_b_minutes=dur_b,
        text_similarity=sim,
        decision="REVIEW_REQUIRED",
        explanation=(
            f"Commercial terms match, but product titles diverge (sim={sim:.2f} < {similarity_threshold}); "
            "held for manual review rather than forced merge."
        ),
    )


def group_sightseeing_offers(offers: list[SightseeingOfferRecord]) -> dict[str, Any]:
    """Group commercially equivalent sightseeing offers across suppliers without merging incompatible variants."""
    n = len(offers)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: int, y: int) -> None:
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    pair_decisions: list[dict[str, Any]] = []
    for i in range(n):
        for j in range(i + 1, n):
            if offers[i].attraction_id != offers[j].attraction_id and normalize_city(offers[i].destination) != normalize_city(offers[j].destination):
                continue
            res = match_sightseeing_offers(offers[i], offers[j])
            pair_decisions.append(res.__dict__)
            if res.decision == "MATCHED":
                union(i, j)

    clusters: dict[int, list[SightseeingOfferRecord]] = {}
    for idx, off in enumerate(offers):
        clusters.setdefault(find(idx), []).append(off)

    grouped: list[dict[str, Any]] = []
    for g_idx, (_, items) in enumerate(sorted(clusters.items(), key=lambda kv: kv[1][0].offer_id), start=1):
        items_sorted = sorted(items, key=lambda x: x.total_price_minor)
        best = items_sorted[0]
        grouped.append(
            {
                "match_group_id": f"SSG_{g_idx:04d}",
                "attraction_id": best.attraction_id,
                "attraction_name": best.attraction_name,
                "destination": best.destination,
                "product_title": best.product_title,
                "access_type": best.access_type,
                "transfer_type": best.transfer_type,
                "meal_type": best.meal_type,
                "guided": best.guided,
                "guide_language": best.guide_language,
                "duration_minutes": normalize_duration_minutes(best.duration_raw),
                "refundable": best.refundable,
                "payment_terms": best.payment_terms,
                "supplier_offer_count": len(items_sorted),
                "lowest_price_minor": best.total_price_minor,
                "offer_ids": [x.offer_id for x in items_sorted],
            }
        )

    return {
        "raw_offer_count": n,
        "consolidated_group_count": len(grouped),
        "equivalent_offers_merged": n - len(grouped),
        "groups": grouped,
        "pair_decisions": pair_decisions,
    }
