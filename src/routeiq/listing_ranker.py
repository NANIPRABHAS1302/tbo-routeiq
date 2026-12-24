"""Two-Stage Customer-Facing Listing Ranker (Phase 3.6E).

Strictly separate from the supplier-level Conditional Expected Net Contribution ranker
(`src/routeiq/ranker.py`), which remains untouched for Stage 1 supplier offer selection.

Stage 1 (Eligibility Gate):
- Excludes unavailable inventory (`available == False`) and offers violating mandatory
  user constraints (max budget, required refundability, required AC/transfer/meal).

Stage 2 (Transparent Customer-Facing Product Ranking):
- Normalized [0, 1] feature scores with configurable experimental weights:
    search_relevance:      0.30
    price_competitiveness: 0.25
    supplier_reliability:  0.20
    content_completeness:  0.15
    verified_guest_rating: 0.10
- Dynamically renormalizes weights over available features when optional inputs
  (e.g., verified_guest_rating) are missing (`None`)—never penalizing missing data as 0.
- Emits customer-safe `"Why recommended?"` explanations derived directly from actual
  feature inputs without exposing private supplier margins or acquisition costs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ListingSortMode = Literal[
    "recommended",
    "price_asc",
    "price_desc",
    "rating",
    "cancellation_flexibility",
]

DEFAULT_EXPERIMENTAL_WEIGHTS: dict[str, float] = {
    "search_relevance": 0.30,
    "price_competitiveness": 0.25,
    "supplier_reliability": 0.20,
    "content_completeness": 0.15,
    "verified_guest_rating": 0.10,
}


@dataclass(frozen=True)
class ListingCandidate:
    product_id: str
    title: str
    product_type: Literal["hotel", "sightseeing"]
    total_price_minor: int
    available: bool = True
    search_relevance: float = 0.75  # [0, 1]
    supplier_reliability: float = 0.85  # [0, 1]
    content_completeness: float = 0.70  # [0, 1]
    verified_guest_rating: float | None = None  # [0, 5] or None if no verified reviews yet
    refundable: bool = True
    cancel_deadline_hrs: int = 24
    payment_terms: str = "pay_now"
    meets_mandatory_filters: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class RankedListing:
    rank: int
    product_id: str
    title: str
    product_type: str
    total_price_minor: int
    listing_score: float
    normalized_features: dict[str, float | None]
    effective_weights: dict[str, float]
    why_recommended: list[str]
    metadata: dict[str, Any] = field(default_factory=dict)


def _clamp01(v: float) -> float:
    return max(0.0, min(1.0, float(v)))


def rank_customer_listings(
    candidates: list[ListingCandidate],
    *,
    sort_by: ListingSortMode = "recommended",
    weights: dict[str, float] | None = None,
    max_budget_minor: int | None = None,
    require_refundable: bool = False,
) -> dict[str, Any]:
    """Run Stage 1 eligibility filtering and Stage 2 customer-facing listing ranking."""
    base_weights = dict(DEFAULT_EXPERIMENTAL_WEIGHTS)
    if weights:
        for k, v in weights.items():
            if k in base_weights and v >= 0:
                base_weights[k] = float(v)

    # Stage 1: Hard eligibility gate — NEVER recommend unavailable inventory
    eligible: list[ListingCandidate] = []
    excluded: list[dict[str, Any]] = []
    for c in candidates:
        reasons: list[str] = []
        if not c.available:
            reasons.append("unavailable_inventory")
        if not c.meets_mandatory_filters:
            reasons.append("failed_mandatory_filter")
        if max_budget_minor is not None and c.total_price_minor > max_budget_minor:
            reasons.append("exceeds_max_budget")
        if require_refundable and not c.refundable:
            reasons.append("non_refundable_excluded")
        if reasons:
            excluded.append({"product_id": c.product_id, "title": c.title, "reasons": reasons})
        else:
            eligible.append(c)

    if not eligible:
        return {
            "sort_by": sort_by,
            "experimental_weights": base_weights,
            "eligible_count": 0,
            "excluded_count": len(excluded),
            "excluded": excluded,
            "ranked": [],
        }

    prices = [c.total_price_minor for c in eligible]
    min_p, max_p = min(prices), max(prices)
    span_p = max_p - min_p

    scored_items: list[tuple[ListingCandidate, float, dict[str, float | None], dict[str, float], list[str]]] = []
    for c in eligible:
        if span_p > 0:
            price_comp = _clamp01(1.0 - (c.total_price_minor - min_p) / span_p)
        else:
            price_comp = 1.0

        norm_feats: dict[str, float | None] = {
            "search_relevance": round(_clamp01(c.search_relevance), 4),
            "price_competitiveness": round(price_comp, 4),
            "supplier_reliability": round(_clamp01(c.supplier_reliability), 4),
            "content_completeness": round(_clamp01(c.content_completeness), 4),
            "verified_guest_rating": (
                round(_clamp01(float(c.verified_guest_rating) / 5.0), 4)
                if c.verified_guest_rating is not None
                else None
            ),
        }

        # Dynamic weight renormalization when optional signals (e.g., verified_guest_rating) are absent
        active_keys = [k for k, v in norm_feats.items() if v is not None]
        w_sum = sum(base_weights[k] for k in active_keys)
        eff_weights = {
            k: round((base_weights[k] / w_sum), 4) if (k in active_keys and w_sum > 0) else 0.0
            for k in base_weights
        }

        score = sum(eff_weights[k] * float(norm_feats[k]) for k in active_keys)
        score = round(score, 4)

        # Customer-safe "Why recommended?" explanations derived from actual normalized inputs
        why: list[str] = []
        if norm_feats["price_competitiveness"] is not None and norm_feats["price_competitiveness"] >= 0.72:
            why.append("Competitive total price among equivalent options")
        if norm_feats["supplier_reliability"] is not None and norm_feats["supplier_reliability"] >= 0.85:
            why.append(f"High fulfillment reliability ({int(round(norm_feats['supplier_reliability'] * 100))}%)")
        if norm_feats["content_completeness"] is not None and norm_feats["content_completeness"] >= 0.75:
            why.append(f"Verified complete property details ({int(round(norm_feats['content_completeness'] * 100))}%)")
        if norm_feats["verified_guest_rating"] is not None and c.verified_guest_rating is not None and c.verified_guest_rating >= 4.0:
            why.append(f"Strong verified guest rating ({c.verified_guest_rating:.1f}/5)")
        if c.refundable:
            why.append(f"Flexible cancellation ({c.cancel_deadline_hrs}h free cancel)" if c.cancel_deadline_hrs > 0 else "Refundable booking option")
        if not why:
            why.append("Balanced relevance, reliability, and total payable price")

        scored_items.append((c, score, norm_feats, eff_weights, why[:3]))

    if sort_by == "price_asc":
        scored_items.sort(key=lambda t: (t[0].total_price_minor, -t[1]))
    elif sort_by == "price_desc":
        scored_items.sort(key=lambda t: (-t[0].total_price_minor, -t[1]))
    elif sort_by == "rating":
        scored_items.sort(key=lambda t: (t[0].verified_guest_rating is None, -(t[0].verified_guest_rating or 0.0), -t[1]))
    elif sort_by == "cancellation_flexibility":
        scored_items.sort(key=lambda t: (not t[0].refundable, -t[0].cancel_deadline_hrs, -t[1]))
    else:
        scored_items.sort(key=lambda t: (-t[1], t[0].total_price_minor))

    ranked = [
        RankedListing(
            rank=idx,
            product_id=c.product_id,
            title=c.title,
            product_type=c.product_type,
            total_price_minor=c.total_price_minor,
            listing_score=score,
            normalized_features=nf,
            effective_weights=ew,
            why_recommended=why,
            metadata=c.metadata,
        ).__dict__
        for idx, (c, score, nf, ew, why) in enumerate(scored_items, start=1)
    ]

    return {
        "sort_by": sort_by,
        "experimental_weights": base_weights,
        "weights_note": "Experimental configurable weights (renormalized automatically when optional signals are missing).",
        "eligible_count": len(ranked),
        "excluded_count": len(excluded),
        "excluded": excluded,
        "ranked": ranked,
    }
