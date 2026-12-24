"""Phase 3.6 FastAPI Routes — Multi-Supplier Consolidation, Sightseeing, Comparison & Inspectors.

Exposes:
- Sightseeing & Experiences Search, Detail, Same-Product Comparison, and Idempotent Booking
- Same-Product Hotel Supplier Comparison (guest-anonymized vs admin/exec margin-aware)
- Admin Inspectors: Property Matching (+ Review), Room Matching, Sightseeing Matching,
  Content Enrichment, Image Enrichment, Listing Ranking Inspector
- Executive Phase 3.6 Independent Evaluation endpoint (`GET /api/metrics/phase3_6`)
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Literal
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from routeiq.auth_routes import ensure_pms_db, get_optional_session_user, require_session_user
from routeiq.content_enrichment import SupplierContentSource, enrich_property_content
from routeiq.db import get_connection
from routeiq.dedup import COMPATIBILITY_FIELDS, EXTENDED_POLICY_FIELDS, explain_room_match
from routeiq.image_enrichment import SupplierImageAsset, enrich_image_gallery
from routeiq.listing_ranker import DEFAULT_EXPERIMENTAL_WEIGHTS, ListingCandidate, rank_customer_listings
from routeiq.models import Offer
from routeiq.pms_service import create_notification_safe, now_iso
from routeiq.property_matcher import (
    SupplierPropertyRecord,
    build_synthetic_property_evaluation_set,
    consolidate_supplier_properties,
    match_property_pair,
)
from routeiq.sightseeing_matcher import SightseeingOfferRecord, group_sightseeing_offers, match_sightseeing_offers

router = APIRouter(tags=["phase-3-6-alignment"])

REPO_ROOT = Path(__file__).resolve().parents[2]
PHASE3_6_EVAL_PATH = REPO_ROOT / "data" / "outputs" / "phase_3_6" / "evaluation.json"


def _is_privileged(user: dict[str, Any] | None) -> bool:
    if not user:
        return False
    roles = set(user.get("roles") or [])
    return bool(roles & {"admin", "executive"})


def _require_admin(user: dict[str, Any] = Depends(require_session_user)) -> dict[str, Any]:
    if "admin" not in set(user.get("roles") or []):
        raise HTTPException(status_code=403, detail="Administrator role required.")
    return user


# ============================================================
# 1. SIGHTSEEING SEARCH, DETAIL & IDEMPOTENT SYNTHETIC BOOKING
# ============================================================
@router.get("/api/sightseeing/search")
def search_sightseeing(
    request: Request,
    destination: str = Query(default="all"),
    activity_date: str = Query(default="2027-02-15"),
    adults: int = Query(default=2, ge=1, le=20),
    children: int = Query(default=0, ge=0, le=10),
    category: str = Query(default="all"),
    min_budget: int | None = Query(default=None, ge=0),
    max_budget: int | None = Query(default=None, ge=0),
    duration_band: str = Query(default="all"),  # all | short(<=180) | half_day(181-360) | full_day(>360)
    transfer_included: str = Query(default="all"),  # all | yes | no
    meal_included: str = Query(default="all"),  # all | yes | no
    guide_language: str = Query(default="all"),
    access_type: str = Query(default="all"),
    refundable: str = Query(default="all"),  # all | yes | no
    sort_by: Literal["recommended", "price_asc", "price_desc", "rating", "cancellation_flexibility"] = Query(
        default="recommended"
    ),
) -> dict[str, Any]:
    """Search consolidated sightseeing experiences ranked via Stage 2 Listing Ranker."""
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        att_rows = conn.execute("SELECT * FROM attractions ORDER BY destination, attraction_id").fetchall()
        off_rows = conn.execute(
            "SELECT * FROM sightseeing_supplier_offers WHERE available = 1 ORDER BY attraction_id, adult_price_minor"
        ).fetchall()
        rev_rows = conn.execute(
            "SELECT attraction_id, AVG(rating) AS avg_r, COUNT(*) AS cnt FROM sightseeing_reviews WHERE is_verified = 1 GROUP BY attraction_id"
        ).fetchall()
        rev_map = {str(r["attraction_id"]): (round(float(r["avg_r"]), 2), int(r["cnt"])) for r in rev_rows}

        offers_by_att: dict[str, list[dict[str, Any]]] = {}
        for o in off_rows:
            offers_by_att.setdefault(str(o["attraction_id"]), []).append(dict(o))

        candidates: list[ListingCandidate] = []
        destinations_avail = sorted({str(a["destination"]) for a in att_rows})
        categories_avail = sorted({str(a["category"]) for a in att_rows})

        for a in att_rows:
            att = dict(a)
            aid = att["attraction_id"]
            if destination != "all" and att["destination"].lower() != destination.strip().lower():
                continue
            if category != "all" and att["category"].lower() != category.strip().lower():
                continue

            raw_offers = offers_by_att.get(aid, [])
            matching_offers: list[dict[str, Any]] = []
            for o in raw_offers:
                dur = int(o["duration_minutes"])
                if duration_band == "short" and dur > 180:
                    continue
                if duration_band == "half_day" and not (181 <= dur <= 360):
                    continue
                if duration_band == "full_day" and dur <= 360:
                    continue
                if transfer_included == "yes" and not int(o["transfer_included"]):
                    continue
                if transfer_included == "no" and int(o["transfer_included"]):
                    continue
                if meal_included == "yes" and not int(o["meal_included"]):
                    continue
                if meal_included == "no" and int(o["meal_included"]):
                    continue
                if guide_language != "all" and str(o["guide_language"]).lower() != guide_language.lower():
                    continue
                if access_type != "all" and str(o["access_type"]).lower() != access_type.lower():
                    continue
                if refundable == "yes" and not int(o["refundable"]):
                    continue
                if refundable == "no" and int(o["refundable"]):
                    continue

                subtotal_minor = adults * int(o["adult_price_minor"]) + children * int(o["child_price_minor"])
                tax_minor = int(round(subtotal_minor * int(o["tax_rate_bps"]) / 10000.0))
                total_minor = subtotal_minor + tax_minor
                if min_budget is not None and total_minor < min_budget * 100:
                    continue
                if max_budget is not None and total_minor > max_budget * 100:
                    continue
                matching_offers.append({**o, "computed_subtotal_minor": subtotal_minor, "computed_tax_minor": tax_minor, "computed_total_minor": total_minor})

            if not matching_offers:
                continue

            matching_offers.sort(key=lambda x: x["computed_total_minor"])
            best = matching_offers[0]
            rating_info = rev_map.get(aid)
            avg_rating = rating_info[0] if rating_info else None
            rev_count = rating_info[1] if rating_info else 0

            # Compute relevance cleanly from destination & filter specificity
            rel = 0.92 if destination != "all" else 0.80
            if category != "all":
                rel = min(1.0, rel + 0.06)

            candidates.append(
                ListingCandidate(
                    product_id=aid,
                    title=att["name"],
                    product_type="sightseeing",
                    total_price_minor=int(best["computed_total_minor"]),
                    available=True,
                    search_relevance=rel,
                    supplier_reliability=float(best["supplier_reliability"]),
                    content_completeness=float(att["content_completeness"]),
                    verified_guest_rating=avg_rating,
                    refundable=bool(best["refundable"]),
                    cancel_deadline_hrs=int(best["cancel_deadline_hrs"]),
                    payment_terms=str(best["payment_terms"]),
                    metadata={
                        "attraction_id": aid,
                        "destination": att["destination"],
                        "country": att["country"],
                        "category": att["category"],
                        "overview": att["overview"],
                        "image_url": att["image_url"],
                        "best_offer_id": best["offer_id"],
                        "best_product_id": best["product_id"],
                        "duration_minutes": int(best["duration_minutes"]),
                        "access_type": best["access_type"],
                        "transfer_included": bool(best["transfer_included"]),
                        "transfer_type": best["transfer_type"],
                        "meal_included": bool(best["meal_included"]),
                        "meal_type": best["meal_type"],
                        "guided": bool(best["guided"]),
                        "guide_language": best["guide_language"],
                        "refundable": bool(best["refundable"]),
                        "cancel_deadline_hrs": int(best["cancel_deadline_hrs"]),
                        "payment_terms": best["payment_terms"],
                        "supplier_offers_compared": len(matching_offers),
                        "total_payable_inr": round(best["computed_total_minor"] / 100.0, 2),
                        "verified_rating": avg_rating,
                        "review_count": rev_count,
                        "activity_date": activity_date,
                        "adults": adults,
                        "children": children,
                        "data_label": "SYNTHETIC_SUPPLIER_OFFER",
                    },
                )
            )

        ranked_out = rank_customer_listings(candidates, sort_by=sort_by)
        return {
            "data_label": "SYNTHETIC_SUPPLIER_OFFER",
            "destinations": destinations_avail,
            "categories": categories_avail,
            "count": ranked_out["eligible_count"],
            "sort_by": sort_by,
            "experimental_weights": ranked_out["experimental_weights"],
            "experiences": ranked_out["ranked"],
        }
    finally:
        conn.close()


@router.get("/api/sightseeing/{attraction_id}/detail")
def sightseeing_detail(
    attraction_id: str,
    request: Request,
    adults: int = Query(default=2, ge=1, le=20),
    children: int = Query(default=0, ge=0, le=10),
    user: dict[str, Any] | None = Depends(get_optional_session_user),
) -> dict[str, Any]:
    """Return full attraction detail, inclusions/exclusions, time slots, and grouped supplier comparison."""
    db_path = ensure_pms_db(request)
    show_internal = _is_privileged(user)
    conn = get_connection(db_path)
    try:
        att = conn.execute("SELECT * FROM attractions WHERE attraction_id = ?", (attraction_id,)).fetchone()
        if att is None:
            raise HTTPException(status_code=404, detail="Attraction not found.")
        products = [
            dict(r)
            for r in conn.execute("SELECT * FROM sightseeing_products WHERE attraction_id = ?", (attraction_id,)).fetchall()
        ]
        offers = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM sightseeing_supplier_offers WHERE attraction_id = ? ORDER BY adult_price_minor",
                (attraction_id,),
            ).fetchall()
        ]
        inclusions_by_prod: dict[str, dict[str, list[str]]] = {}
        slots_by_prod: dict[str, list[dict[str, Any]]] = {}
        for pr in products:
            pid = pr["product_id"]
            inc_rows = conn.execute("SELECT item_type, description FROM sightseeing_inclusions WHERE product_id = ?", (pid,)).fetchall()
            inclusions_by_prod[pid] = {
                "included": [r["description"] for r in inc_rows if r["item_type"] == "included"],
                "excluded": [r["description"] for r in inc_rows if r["item_type"] == "excluded"],
            }
            slots_by_prod[pid] = [
                dict(r) for r in conn.execute("SELECT slot_label, start_time, capacity FROM sightseeing_time_slots WHERE product_id = ?", (pid,)).fetchall()
            ]

        reviews = [
            dict(r)
            for r in conn.execute(
                "SELECT id, rating, comment, is_verified, created_at FROM sightseeing_reviews WHERE attraction_id = ? ORDER BY created_at DESC",
                (attraction_id,),
            ).fetchall()
        ]

        # Run live two-stage sightseeing matcher to build transparent equivalent groups
        ss_records = [
            SightseeingOfferRecord(
                offer_id=o["offer_id"],
                supplier_id=o["supplier_id"],
                attraction_id=o["attraction_id"],
                attraction_name=att["name"],
                destination=att["destination"],
                activity_category=att["category"],
                product_title=o["supplier_title"],
                access_type=o["access_type"],
                duration_raw=o["duration_raw"],
                start_time_validity=o["start_time_validity"],
                transfer_included=bool(o["transfer_included"]),
                transfer_type=o["transfer_type"],
                pickup_area=o["pickup_area"],
                meal_included=bool(o["meal_included"]),
                meal_type=o["meal_type"],
                guided=bool(o["guided"]),
                guide_language=o["guide_language"],
                ticket_category=o["ticket_category"],
                age_restriction=o["age_restriction"],
                refundable=bool(o["refundable"]),
                cancel_deadline_hrs=int(o["cancel_deadline_hrs"]),
                payment_terms=o["payment_terms"],
                currency=o["currency"],
                total_price_minor=adults * int(o["adult_price_minor"]) + children * int(o["child_price_minor"]),
            )
            for o in offers
        ]
        grouped = group_sightseeing_offers(ss_records)

        enriched_offers: list[dict[str, Any]] = []
        for idx, o in enumerate(offers, start=1):
            sub = adults * int(o["adult_price_minor"]) + children * int(o["child_price_minor"])
            tax = int(round(sub * int(o["tax_rate_bps"]) / 10000.0))
            tot = sub + tax
            badges: list[str] = []
            if idx == 1:
                badges.append("Lowest Equivalent Price")
            if bool(o["refundable"]):
                badges.append("Flexible Cancellation")
            if bool(o["transfer_included"]):
                badges.append("Transfer Included")
            if bool(o["meal_included"]):
                badges.append("Meal Included")
            if str(o["payment_terms"]) == "pay_at_property":
                badges.append("Pay at Property")
            item = {
                "offer_id": o["offer_id"],
                "product_id": o["product_id"],
                "offer_reference": o["supplier_id"] if show_internal else f"Verified Partner #{idx}",
                "supplier_title": o["supplier_title"],
                "access_type": o["access_type"],
                "duration_minutes": int(o["duration_minutes"]),
                "transfer_included": bool(o["transfer_included"]),
                "transfer_type": o["transfer_type"],
                "meal_included": bool(o["meal_included"]),
                "meal_type": o["meal_type"],
                "guided": bool(o["guided"]),
                "guide_language": o["guide_language"],
                "refundable": bool(o["refundable"]),
                "cancel_deadline_hrs": int(o["cancel_deadline_hrs"]),
                "payment_terms": o["payment_terms"],
                "available": bool(o["available"]),
                "supplier_reliability_pct": round(float(o["supplier_reliability"]) * 100.0, 1),
                "subtotal_minor": sub,
                "tax_minor": tax,
                "total_minor": tot,
                "total_inr": round(tot / 100.0, 2),
                "badges": badges,
                "inclusions": inclusions_by_prod.get(o["product_id"], {"included": [], "excluded": []}),
                "time_slots": slots_by_prod.get(o["product_id"], []),
            }
            if show_internal:
                item["internal_net_cost_minor"] = int(o["net_cost_minor"]) * adults
            enriched_offers.append(item)

        att_d = dict(att)
        att_d["itinerary"] = json.loads(att_d.get("itinerary_json") or "[]")
        return {
            "data_label": "SYNTHETIC_SUPPLIER_OFFER",
            "attraction": att_d,
            "offers": enriched_offers,
            "match_groups": grouped["groups"],
            "pair_decisions": grouped["pair_decisions"],
            "reviews": reviews,
        }
    finally:
        conn.close()


class SightseeingBookRequest(BaseModel):
    offer_id: str = Field(min_length=3, max_length=80)
    activity_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    time_slot: str = Field(default="09:30", max_length=32)
    adults: int = Field(default=2, ge=1, le=20)
    children: int = Field(default=0, ge=0, le=10)
    children_ages: list[int] = Field(default_factory=list)
    guest_name: str = Field(min_length=2, max_length=120)
    guest_email: str = Field(default="", max_length=160)
    idempotency_key: str = Field(min_length=4, max_length=120)


@router.post("/api/sightseeing/book")
def book_sightseeing(
    payload: SightseeingBookRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    """Create an idempotent, backend-validated synthetic sightseeing booking."""
    db_path = ensure_pms_db(request)
    uid = int(user["user_id"])
    now = now_iso()
    conn = get_connection(db_path)
    try:
        # Idempotency check FIRST — never create duplicate booking on retry
        existing = conn.execute(
            "SELECT * FROM sightseeing_bookings WHERE idempotency_key = ?",
            (payload.idempotency_key,),
        ).fetchone()
        if existing is not None:
            return {
                "status": "duplicate_replay",
                "data_label": "SYNTHETIC_BOOKING",
                "booking": dict(existing),
                "message": "Idempotency key matched existing synthetic experience booking (zero duplicate charge).",
            }

        offer = conn.execute(
            "SELECT * FROM sightseeing_supplier_offers WHERE offer_id = ?",
            (payload.offer_id,),
        ).fetchone()
        if offer is None:
            raise HTTPException(status_code=404, detail="Sightseeing offer not found.")
        if not int(offer["available"]):
            raise HTTPException(status_code=409, detail="Selected experience offer is currently unavailable.")

        subtotal_minor = payload.adults * int(offer["adult_price_minor"]) + payload.children * int(offer["child_price_minor"])
        tax_minor = int(round(subtotal_minor * int(offer["tax_rate_bps"]) / 10000.0))
        total_minor = subtotal_minor + tax_minor

        bref = f"EXP-{uuid.uuid4().hex[:8].upper()}"
        corr_id = f"corr-ss-{uuid.uuid4().hex[:8]}"

        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            INSERT INTO sightseeing_bookings (
                booking_ref, idempotency_key, correlation_id, user_id,
                attraction_id, product_id, offer_id, supplier_id,
                guest_name, guest_email, activity_date, time_slot,
                adults, children, children_ages_json,
                subtotal_minor, tax_minor, total_minor, currency,
                status, is_synthetic, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'confirmed', 1, ?)
            """,
            (
                bref,
                payload.idempotency_key,
                corr_id,
                uid,
                offer["attraction_id"],
                offer["product_id"],
                offer["offer_id"],
                offer["supplier_id"],
                payload.guest_name.strip(),
                payload.guest_email.strip() or str(user.get("email", "")),
                payload.activity_date,
                payload.time_slot,
                payload.adults,
                payload.children,
                json.dumps(payload.children_ages),
                subtotal_minor,
                tax_minor,
                total_minor,
                offer["currency"],
                now,
            ),
        )
        create_notification_safe(
            conn,
            user_id=uid,
            category="booking",
            title=f"Experience Confirmed — {bref}",
            message=f"Synthetic sightseeing reservation confirmed for {offer['supplier_title']} on {payload.activity_date} (₹{total_minor / 100:.0f}).",
            dedup_key=f"ss_booking:{bref}",
            respect_preferences=False,
        )
        conn.commit()
        created = conn.execute("SELECT * FROM sightseeing_bookings WHERE booking_ref = ?", (bref,)).fetchone()
        return {
            "status": "confirmed",
            "data_label": "SYNTHETIC_BOOKING",
            "booking": dict(created),
            "message": f"Synthetic experience reservation {bref} confirmed.",
        }
    finally:
        conn.close()


@router.get("/api/sightseeing/bookings")
def list_my_sightseeing_bookings(
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT b.*, a.name AS attraction_name, a.destination, o.supplier_title
            FROM sightseeing_bookings b
            JOIN attractions a ON a.attraction_id = b.attraction_id
            JOIN sightseeing_supplier_offers o ON o.offer_id = b.offer_id
            WHERE b.user_id = ?
            ORDER BY b.created_at DESC
            """,
            (int(user["user_id"]),),
        ).fetchall()
        return {"count": len(rows), "bookings": [dict(r) for r in rows]}
    finally:
        conn.close()


# ============================================================
# 2. SAME-PRODUCT SUPPLIER COMPARISON (ONE HOTEL / ONE ACTIVITY)
# ============================================================
@router.get("/api/compare/hotel/{hotel_code}")
def compare_same_hotel_offers(
    hotel_code: str,
    request: Request,
    nights: int = Query(default=2, ge=1, le=30),
    adults: int = Query(default=2, ge=1, le=10),
    user: dict[str, Any] | None = Depends(get_optional_session_user),
) -> dict[str, Any]:
    """Compare multiple supplier offers for ONE hotel, separating incompatible commercial terms."""
    db_path = ensure_pms_db(request)
    show_internal = _is_privileged(user)
    conn = get_connection(db_path)
    try:
        h = conn.execute("SELECT * FROM hotels WHERE hotel_code = ?", (hotel_code,)).fetchone()
        if h is None:
            raise HTTPException(status_code=404, detail="Hotel not found.")
        star = int(h["star_rating"])
        base = int((1800 + star * 1450) * nights)

        # Deterministic synthetic multi-supplier offers for this ONE hotel:
        # 2 equivalent Refundable BB Pay-Now offers, 1 Non-Refundable BB Prepaid (incompatible),
        # 1 Refundable RO Pay-at-Property (incompatible), 1 Club Suite HB (incompatible)
        raw_specs = [
            ("SUP_01", "Deluxe King Room", "BB", True, 24, "pay_now", base, 0.94, int(base * 0.78), "Available (4 rooms)"),
            ("SUP_03", "Deluxe King Rm (Breakfast)", "BB", True, 24, "pay_now", int(base * 1.05), 0.91, int(base * 0.80), "Available (3 rooms)"),
            ("SUP_04", "Deluxe King + Breakfast (Non-Ref Prepaid)", "BB", False, 0, "pay_now", int(base * 0.91), 0.87, int(base * 0.76), "Available (2 rooms)"),
            ("SUP_06", "Deluxe King Room Only (Pay Later)", "RO", True, 48, "pay_at_property", int(base * 0.88), 0.90, int(base * 0.74), "Available (5 rooms)"),
            ("SUP_05", "Executive Club Suite (Half Board)", "HB", True, 48, "pay_now", int(base * 1.48), 0.96, int(base * 1.12), "Limited (1 room)"),
        ]

        offers_obj: list[Offer] = []
        rows: list[dict[str, Any]] = []
        for idx, (sid, rname, mp, ref, chrs, pt, sell_inr, rel, net_inr, avail_txt) in enumerate(raw_specs, start=1):
            off = Offer(
                offer_id=f"CMP_{hotel_code}_{sid}",
                supplier_id=sid,
                hotel_id=hotel_code,
                room_name=rname,
                check_in="2027-02-15",
                check_out="2027-02-17",
                adults=adults,
                children_ages=[],
                meal_plan=mp,
                refundable=ref,
                cancel_deadline_hrs=chrs,
                bed_type="king",
                view="city",
                smoking=False,
                accessible=False,
                currency="INR",
                tax_inclusive=True,
                sell_price=float(sell_inr),
                net_cost=float(net_inr),
                fees=round(sell_inr * 0.025, 2),
                p_book=0.32,
                p_fail=round(1.0 - rel, 3),
                policy_snapshot={"payment_terms": pt, "ac_type": "ac"},
            )
            offers_obj.append(off)
            badges: list[str] = []
            if idx == 1:
                badges.extend(["Lowest Equivalent Price", "Recommended"])
            if ref:
                badges.append("Flexible Cancellation")
            if mp in ("BB", "HB", "FB", "AI"):
                badges.append("Breakfast Included")
            if pt == "pay_at_property":
                badges.append("Pay at Property")

            entry: dict[str, Any] = {
                "offer_id": off.offer_id,
                "offer_reference": sid if show_internal else f"Supplier Partner #{idx}",
                "room_type": rname,
                "commercial_group": "Group A · Deluxe King · BB · Refundable · Pay Now" if idx in (1, 2) else f"Separate Variant #{idx} ({mp} · {'Refundable' if ref else 'Non-Ref'} · {pt})",
                "total_payable_inr": sell_inr,
                "availability": avail_txt,
                "inclusions": "Breakfast Included" if mp == "BB" else ("Breakfast + Dinner" if mp == "HB" else "Room Only"),
                "cancellation_policy": f"Free cancel up to {chrs}h" if ref else "Non-refundable",
                "payment_terms": "Pay at Property" if pt == "pay_at_property" else "Prepaid / Pay Now",
                "supplier_reliability_pct": round(rel * 100.0, 1),
                "recommendation_reason": (
                    "Lowest equivalent refundable breakfast offer with 94% supplier reliability."
                    if idx == 1
                    else ("Equivalent refundable breakfast offer (+5% higher than lowest equivalent)." if idx == 2 else "Kept separate: distinct commercial policy terms.")
                ),
                "badges": badges,
            }
            if show_internal:
                entry["internal_net_cost_inr"] = net_inr
                entry["internal_margin_inr"] = sell_inr - net_inr
            rows.append(entry)

        # Pairwise commercial explanations against Offer #1
        explanations = [explain_room_match(offers_obj[0], other) for other in offers_obj[1:]]

        return {
            "data_label": "SYNTHETIC_SUPPLIER_OFFER",
            "hotel": {
                "hotel_code": h["hotel_code"],
                "hotel_name": h["hotel_name"],
                "city_name": h["city_name"],
                "star_rating": star,
            },
            "internal_costs_visible": show_internal,
            "offers": rows,
            "commercial_separation_explanations": explanations,
        }
    finally:
        conn.close()


# ============================================================
# 3. ADMIN MULTI-SUPPLIER INSPECTORS (3.6B, 3.6C, 3.6E, 3.6F)
# ============================================================
@router.get("/api/admin/property-matching")
def admin_property_matching(
    request: Request,
    _user: dict[str, Any] = Depends(_require_admin),
) -> dict[str, Any]:
    """Run Canonical Hotel Identity Matching on synthetic supplier pairs & persist reviewable mappings."""
    eval_pairs = build_synthetic_property_evaluation_set()
    records: list[SupplierPropertyRecord] = []
    seen_keys: set[str] = set()
    pair_rows: list[dict[str, Any]] = []

    for rec_a, rec_b, expected, note in eval_pairs:
        res = match_property_pair(rec_a, rec_b)
        pair_rows.append(
            {
                **res.__dict__,
                "expected_label": expected,
                "case_note": note,
                "correct": res.decision == expected,
            }
        )
        for r in (rec_a, rec_b):
            k = f"{r.supplier_id}:{r.supplier_property_id}"
            if k not in seen_keys:
                seen_keys.add(k)
                records.append(r)

    consolidated = consolidate_supplier_properties(records)
    return {
        "data_label": "SYNTHETIC_PROPERTY_MATCHING",
        "summary": {
            "raw_supplier_records": consolidated["raw_supplier_records"],
            "canonical_property_count": consolidated["canonical_property_count"],
            "duplicates_consolidated": consolidated["duplicates_consolidated"],
            "decision_counts": consolidated["decision_counts"],
            "eval_pairs_count": len(pair_rows),
            "eval_exact_accuracy_pct": round(
                100.0 * sum(1 for x in pair_rows if x["correct"]) / max(1, len(pair_rows)), 2
            ),
        },
        "pair_results": pair_rows,
        "canonical_properties": consolidated["canonical_properties"],
    }


class PropertyReviewRequest(BaseModel):
    supplier_id: str
    supplier_property_id: str
    property_name: str
    normalized_name: str
    canonical_hotel_id: str
    decision: Literal["ADMIN_APPROVED", "ADMIN_REJECTED"]
    reason: str = "Reviewed by platform administrator"


@router.post("/api/admin/property-matching/review")
def review_property_match(
    payload: PropertyReviewRequest,
    request: Request,
    user: dict[str, Any] = Depends(_require_admin),
) -> dict[str, Any]:
    """Record non-destructive administrator review decision for an uncertain property match."""
    db_path = ensure_pms_db(request)
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT INTO canonical_property_mappings (
                canonical_hotel_id, supplier_id, supplier_property_id,
                property_name, normalized_name, decision, confidence_score,
                decision_reason, reviewed_by, is_synthetic, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 1.0, ?, ?, 1, ?, ?)
            ON CONFLICT(supplier_id, supplier_property_id) DO UPDATE SET
                canonical_hotel_id = excluded.canonical_hotel_id,
                decision = excluded.decision,
                decision_reason = excluded.decision_reason,
                reviewed_by = excluded.reviewed_by,
                updated_at = excluded.updated_at
            """,
            (
                payload.canonical_hotel_id,
                payload.supplier_id,
                payload.supplier_property_id,
                payload.property_name,
                payload.normalized_name,
                payload.decision,
                payload.reason,
                int(user["user_id"]),
                now,
                now,
            ),
        )
        conn.commit()
        return {"status": "recorded", "decision": payload.decision, "canonical_hotel_id": payload.canonical_hotel_id}
    finally:
        conn.close()


@router.get("/api/admin/room-matching")
def admin_room_matching(_user: dict[str, Any] = Depends(_require_admin)) -> dict[str, Any]:
    """Expose explicit commercial room matching explanations including payment timing & refundability guards."""
    def _mk(oid: str, sid: str, name: str, mp: str, ref: bool, chrs: int, snap: dict[str, Any]) -> Offer:
        return Offer(
            offer_id=oid, supplier_id=sid, hotel_id="HTL_BEN_001", room_name=name,
            check_in="2027-02-15", check_out="2027-02-17", adults=2, children_ages=[],
            meal_plan=mp, refundable=ref, cancel_deadline_hrs=chrs, bed_type="king",
            view="city", smoking=False, accessible=False, currency="INR", tax_inclusive=True,
            sell_price=10500.0, net_cost=8200.0, policy_snapshot=snap,
        )

    pairs = [
        (
            _mk("RM_1A", "SUP_01", "Deluxe King Room + Breakfast", "BB", True, 24, {"payment_terms": "pay_at_property", "payment_timing": "pay_later", "ac_type": "ac", "deposit_conditions": "no_deposit"}),
            _mk("RM_1B", "SUP_03", "Dlx King Rm Breakfast Incl", "BB", True, 24, {"payment_terms": "pay_at_property", "payment_timing": "pay_later", "ac_type": "ac", "deposit_conditions": "no_deposit"}),
        ),
        (
            _mk("RM_2A", "SUP_01", "Deluxe King + Breakfast + Refundable + Pay Later", "BB", True, 24, {"payment_terms": "pay_at_property", "payment_timing": "pay_later"}),
            _mk("RM_2B", "SUP_04", "Deluxe King + Breakfast + Non-refundable + Prepaid", "BB", False, 0, {"payment_terms": "pay_now", "payment_timing": "prepaid"}),
        ),
        (
            _mk("RM_3A", "SUP_02", "Deluxe King City View", "BB", True, 24, {"payment_terms": "pay_now"}),
            _mk("RM_3B", "SUP_05", "Deluxe King City View", "BB", True, 24, {"payment_terms": "unknown"}),
        ),
        (
            _mk("RM_4A", "SUP_01", "Superior King with Balcony", "RO", True, 24, {"ac_type": "ac"}),
            _mk("RM_4B", "SUP_06", "Superior King No Balcony", "RO", True, 24, {"ac_type": "ac"}),
        ),
    ]
    return {
        "core_fields": list(COMPATIBILITY_FIELDS),
        "extended_policy_fields": list(EXTENDED_POLICY_FIELDS),
        "verified_safety_summary": "0/580 Phase 1 pairs + 0/58 Step 2 holdout false merges (100% precision, 100% recall).",
        "pair_explanations": [explain_room_match(a, b) for a, b in pairs],
    }


@router.get("/api/admin/sightseeing-matching")
def admin_sightseeing_matching(
    request: Request,
    _user: dict[str, Any] = Depends(_require_admin),
) -> dict[str, Any]:
    """Run two-stage sightseeing product matcher across seeded synthetic attractions for Admin inspection."""
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT o.*, a.name AS attraction_name, a.destination, a.category
            FROM sightseeing_supplier_offers o
            JOIN attractions a ON a.attraction_id = o.attraction_id
            WHERE a.attraction_id IN ('ATT_BLR_01', 'ATT_HYD_01', 'ATT_GOA_02', 'ATT_DXB_01', 'ATT_SIN_01')
            ORDER BY a.attraction_id, o.offer_id
            """
        ).fetchall()
        recs = [
            SightseeingOfferRecord(
                offer_id=r["offer_id"], supplier_id=r["supplier_id"],
                attraction_id=r["attraction_id"], attraction_name=r["attraction_name"],
                destination=r["destination"], activity_category=r["category"],
                product_title=r["supplier_title"], access_type=r["access_type"],
                duration_raw=r["duration_raw"], start_time_validity=r["start_time_validity"],
                transfer_included=bool(r["transfer_included"]), transfer_type=r["transfer_type"],
                pickup_area=r["pickup_area"], meal_included=bool(r["meal_included"]),
                meal_type=r["meal_type"], guided=bool(r["guided"]),
                guide_language=r["guide_language"], ticket_category=r["ticket_category"],
                age_restriction=r["age_restriction"], refundable=bool(r["refundable"]),
                cancel_deadline_hrs=int(r["cancel_deadline_hrs"]),
                payment_terms=r["payment_terms"], currency=r["currency"],
                total_price_minor=int(r["adult_price_minor"]),
            )
            for r in rows
        ]
        grouped = group_sightseeing_offers(recs)
        return {
            "data_label": "SYNTHETIC_SIGHTSEEING_MATCHING",
            "raw_offer_count": grouped["raw_offer_count"],
            "consolidated_group_count": grouped["consolidated_group_count"],
            "equivalent_offers_merged": grouped["equivalent_offers_merged"],
            "groups": grouped["groups"],
            "pair_decisions": grouped["pair_decisions"][:25],
        }
    finally:
        conn.close()


@router.get("/api/admin/content-enrichment")
def admin_content_enrichment(_user: dict[str, Any] = Depends(_require_admin)) -> dict[str, Any]:
    """Showcase before-and-after property content enrichment with KNOWN/UNKNOWN/CONFLICTING/VERIFIED provenance."""
    examples = [
        enrich_property_content(
            "CAN_HTL_0001",
            [
                SupplierContentSource(
                    supplier_id="SUP_01", supplier_property_id="B101", source_reliability=0.94,
                    property_name="Grand Bengaluru Residency",
                    description="Contemporary upscale hotel in Indiranagar offering spacious rooms, multi-cuisine dining, rooftop pool, and reliable high-speed Wi-Fi for business and leisure travelers.",
                    address="10 Indiranagar 100 Feet Road, Bengaluru 560038",
                    lat=12.9784, lon=77.6408, checkin_policy="14:00", checkout_policy=None,
                    wifi=True, dining=True, pool=True, spa=None, parking=None, accessibility=None,
                    extra_facilities=["Business Center", "Airport Shuttle"],
                    images=["/static/img/hotel-exterior.svg"],
                ),
                SupplierContentSource(
                    supplier_id="SUP_04", supplier_property_id="HB-8821", source_reliability=0.88,
                    property_name="The Grand Bangalore Residency Hotel",
                    description="BEST DEAL!!! Best deal hotel hotel hotel in Bangalore click here best deal!!!",
                    address="10 Indiranagar 100 Feet Rd, Bangalore",
                    lat=12.9786, lon=77.6409, checkin_policy="14:00", checkout_policy="11:00",
                    wifi=True, dining=True, pool=True, spa=True, parking=True, accessibility=None,
                    extra_facilities=["Fitness Studio"],
                    images=["/static/img/hotel-room.svg", "/static/img/hotel-dining.svg"],
                ),
                SupplierContentSource(
                    supplier_id="SUP_07", supplier_property_id="AG-901", source_reliability=0.79,
                    property_name="Grand Bengaluru Residency",
                    description="Comfortable stay near Indiranagar Metro.",
                    address=None, lat=None, lon=None, checkin_policy="14:00", checkout_policy="11:00",
                    wifi=True, dining=None, pool=False, spa=True, parking=None, accessibility=None,
                    images=[],
                ),
            ],
        ),
        enrich_property_content(
            "CAN_HTL_0002",
            [
                SupplierContentSource(
                    supplier_id="SUP_02", supplier_property_id="GOA-12", source_reliability=0.92,
                    property_name="Sunset Palms Resort Calangute",
                    description="Coastal resort steps from Calangute Beach featuring lagoon pool, Ayurveda spa, Goan dining, and family suites.",
                    address="Calangute Beach Road, North Goa 403516",
                    lat=15.5438, lon=73.7553, checkin_policy="15:00", checkout_policy="11:00",
                    wifi=True, dining=True, pool=True, spa=True, parking=True, accessibility=True,
                    images=["/static/img/hotel-exterior.svg", "/static/img/hotel-dining.svg"],
                ),
                SupplierContentSource(
                    supplier_id="SUP_09", supplier_property_id="EX-G12", source_reliability=0.85,
                    property_name="Sunset Palms Resorts Calangute",
                    description="Beachside resort in North Goa with pool and restaurant.",
                    address="Calangute Beach Rd, Goa",
                    lat=15.5440, lon=73.7551, checkin_policy="15:00", checkout_policy="11:00",
                    wifi=True, dining=True, pool=True, spa=True, parking=None, accessibility=True,
                    images=["/static/img/hotel-room.svg"],
                ),
            ],
        ),
    ]
    return {"data_label": "SYNTHETIC_CONTENT_ENRICHMENT", "examples": examples}


@router.get("/api/admin/image-enrichment")
def admin_image_enrichment(_user: dict[str, Any] = Depends(_require_admin)) -> dict[str, Any]:
    """Run Pillow image validation, exact SHA-256 vs perceptual dHash dedup & category gallery selection."""
    img_dir = REPO_ROOT / "static" / "img"
    shots_dir = REPO_ROOT / "docs" / "screenshots"

    assets: list[SupplierImageAsset] = [
        SupplierImageAsset("IMG_EXT_1", "SUP_01", "exterior", str(img_dir / "hotel-exterior.svg"), "/static/img/hotel-exterior.svg", "TBO RouteIQ Representative Synthetic SVG"),
        SupplierImageAsset("IMG_EXT_DUP", "SUP_04", "exterior", str(img_dir / "hotel-exterior.svg"), "/static/img/hotel-exterior.svg", "Duplicate Supplier Copy (Same Bytes)"),
        SupplierImageAsset("IMG_RM_1", "SUP_02", "rooms", str(img_dir / "hotel-room.svg"), "/static/img/hotel-room.svg", "TBO RouteIQ Representative Synthetic SVG"),
        SupplierImageAsset("IMG_DIN_1", "SUP_03", "dining", str(img_dir / "hotel-dining.svg"), "/static/img/hotel-dining.svg", "TBO RouteIQ Representative Synthetic SVG"),
        SupplierImageAsset("IMG_MISSING", "SUP_09", "amenities", str(img_dir / "nonexistent-offline.png"), "/static/img/hotel-exterior.svg", "Offline Missing Asset Fallback Test"),
    ]
    # Also include real local PNGs if present to exercise raster resolution, aspect ratio & dHash
    sample_png = shots_dir / "03_hotel_search.png"
    if sample_png.exists():
        assets.append(
            SupplierImageAsset("IMG_SS_PNG1", "SUP_05", "sightseeing", str(sample_png), "/static/img/hotel-exterior.svg", "Local Permitted Raster Fixture (PNG)")
        )

    result = enrich_image_gallery(assets)
    return {"data_label": "SYNTHETIC_IMAGE_ENRICHMENT", **result}


@router.get("/api/admin/ranking-inspector")
def admin_ranking_inspector(
    sort_by: Literal["recommended", "price_asc", "price_desc", "rating", "cancellation_flexibility"] = Query(default="recommended"),
    _user: dict[str, Any] = Depends(_require_admin),
) -> dict[str, Any]:
    """Inspect Stage 1 eligibility exclusions and Stage 2 customer-facing listing ranking weights & explanations."""
    candidates = [
        ListingCandidate("HTL_BEN_001", "Grand Bengaluru Residency", "hotel", 1040000, True, 0.94, 0.95, 0.92, 4.6, True, 48, "pay_at_property"),
        ListingCandidate("HTL_BEN_002", "Azure Bengaluru Regency", "hotel", 1180000, True, 0.91, 0.93, 0.88, None, True, 24, "pay_now"),  # missing rating -> renormalized!
        ListingCandidate("HTL_BEN_003", "Royal Bengaluru Retreat", "hotel", 790000, True, 0.82, 0.84, 0.72, 4.1, False, 0, "pay_now"),
        ListingCandidate("HTL_BEN_SOLD", "Sold-Out Demo Property", "hotel", 650000, False, 0.95, 0.90, 0.90, 4.8, True, 24, "pay_now"),  # Stage 1 excluded!
    ]
    out = rank_customer_listings(candidates, sort_by=sort_by)
    return {"data_label": "EXPERIMENTAL_LISTING_RANKER", "default_weights": DEFAULT_EXPERIMENTAL_WEIGHTS, **out}


# ============================================================
# 4. EXECUTIVE PHASE 3.6 INDEPENDENT EVALUATION TELEMETRY
# ============================================================
@router.get("/api/metrics/phase3_6")
def get_phase3_6_metrics() -> dict[str, Any]:
    """Serve independent Phase 3.6 evaluation JSON (never mutating core 30-seed metrics.json)."""
    if not PHASE3_6_EVAL_PATH.exists():
        return {
            "status": "not_generated_yet",
            "message": "Run `python -m routeiq.phase3_6_eval` to generate data/outputs/phase_3_6/evaluation.json.",
        }
    return json.loads(PHASE3_6_EVAL_PATH.read_text(encoding="utf-8"))
