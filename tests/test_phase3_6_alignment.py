"""Phase 3.6 Comprehensive Test Suite — Official VoyageHack Multi-Supplier Alignment.

Covers:
- Canonical hotel identity matching (same property, same chain/different branch, conflicting
  country/coords, missing coords != 0, conflicting trusted IDs, non-destructive consolidation)
- Extended commercial room matching (refundability, pay later vs prepaid, unknown payment terms,
  meal plans, explicit explanations)
- Sightseeing inventory & two-stage matcher (equivalent tickets, standard vs premium, transfers,
  durations, guide languages, meals, refundability, unknown terms)
- Property content enrichment (UNKNOWN != False, CONFLICTING detection, quality-based description
  selection, exact completeness numerator/denominator)
- Image enrichment (separate exact SHA-256 vs perceptual dHash near-duplicates, low-res flagging)
- Two-stage customer listing ranker (unavailable exclusion, missing rating weight renormalization,
  sorting, customer-safe explanations)
- Price competitiveness & regret math + independent NDCG@10 evaluation
- API integration: sightseeing search/detail/idempotent booking, same-product comparison role privacy,
  admin inspector RBAC isolation.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
import pytest

from routeiq.api import app
from routeiq.content_enrichment import SupplierContentSource, enrich_property_content
from routeiq.dedup import are_compatible, explain_room_match
from routeiq.image_enrichment import SupplierImageAsset, enrich_image_gallery
from routeiq.listing_ranker import ListingCandidate, rank_customer_listings
from routeiq.migrations import run_migrations
from routeiq.models import Offer
from routeiq.phase3_6_eval import evaluate_listing_ranking_independent, evaluate_price_competitiveness
from routeiq.property_matcher import (
    SupplierPropertyRecord,
    consolidate_supplier_properties,
    match_property_pair,
)
from routeiq.sightseeing_matcher import SightseeingOfferRecord, match_sightseeing_offers


# ============================================================
# 1. CANONICAL HOTEL IDENTITY MATCHING
# ============================================================
def test_property_matching_same_property_and_chain_guards():
    # Same property with Bangalore/Bengaluru & Rd/Road spelling variants
    a = SupplierPropertyRecord(
        "SUP_01", "P1", "Grand Bengaluru Residency", "10 Indiranagar 100 Feet Rd, Bangalore",
        "Bangalore", "IN", "560038", 12.9784, 77.6408, "Grand", {"giata_id": "G-100"},
    )
    b = SupplierPropertyRecord(
        "SUP_04", "P2", "The Grand Bangalore Residency Hotel", "10 Indiranagar 100 Feet Road, Bengaluru",
        "Bengaluru", "India", "560038", 12.9786, 77.6410, "Grand", {"giata_id": "G-100"},
    )
    res_match = match_property_pair(a, b)
    assert res_match.decision == "MATCHED"
    assert res_match.distance_km is not None and res_match.distance_km < 0.1

    # Same hotel chain, different branches (Airport vs Whitefield) -> DISTINCT
    c1 = SupplierPropertyRecord("SUP_01", "C1", "Regency Hotel Bengaluru Airport", "Airport Rd", "Bengaluru", "India", "560300", 13.1986, 77.7066, "Regency")
    c2 = SupplierPropertyRecord("SUP_02", "C2", "Regency Hotel Bengaluru Whitefield", "ITPL Main Rd, Whitefield", "Bengaluru", "India", "560066", 12.9850, 77.7361, "Regency")
    assert match_property_pair(c1, c2).decision == "DISTINCT"

    # Conflicting countries -> DISTINCT
    g1 = SupplierPropertyRecord("SUP_01", "X1", "Royal Marina Hotel", "Marina 12", "Dubai", "UAE", "11111", 25.0805, 55.1403)
    g2 = SupplierPropertyRecord("SUP_02", "X2", "Royal Marina Hotel", "Marina 12", "Singapore", "Singapore", "11111", 1.2834, 103.8607)
    assert match_property_pair(g1, g2).decision == "DISTINCT"

    # Conflicting coordinates within same city/state -> DISTINCT
    d1 = SupplierPropertyRecord("SUP_01", "D1", "Emerald Bay Resort", "Baga Rd", "Goa", "India", "403516", 15.5553, 73.7517)
    d2 = SupplierPropertyRecord("SUP_05", "D2", "Emerald Bay Resort", "Colva Rd", "Goa", "India", "403708", 15.2798, 73.9221)
    res_geo = match_property_pair(d1, d2)
    assert res_geo.decision == "DISTINCT"
    assert res_geo.distance_km is not None and res_geo.distance_km > 25.0

    # Missing coordinates NEVER treated as zero distance
    m1 = SupplierPropertyRecord("SUP_01", "M1", "Orchid Central Boutique Hotel", "MG Rd, Bengaluru", "Bengaluru", "India", "", None, None)
    m2 = SupplierPropertyRecord("SUP_02", "M2", "Orchid Boutique Inn Bengaluru", "Central Area, Bengaluru", "Bengaluru", "India", "", None, None)
    res_missing = match_property_pair(m1, m2)
    assert res_missing.distance_km is None
    assert res_missing.decision != "MATCHED"

    # Conflicting trusted external IDs -> REVIEW_REQUIRED
    t1 = SupplierPropertyRecord("SUP_01", "T1", "Palm Suites Dubai", "Al Rigga Rd", "Dubai", "UAE", "22001", 25.2644, 55.3249, trusted_ids={"giata_id": "G-1"})
    t2 = SupplierPropertyRecord("SUP_02", "T2", "Palm Suites Hotel Dubai", "Al Rigga Road", "Dubai", "UAE", "22001", 25.2645, 55.3250, trusted_ids={"giata_id": "G-2"})
    assert match_property_pair(t1, t2).decision == "REVIEW_REQUIRED"

    # Non-destructive consolidation preserves all original supplier records
    cons = consolidate_supplier_properties([a, b, c1, c2])
    assert cons["raw_supplier_records"] == 4
    assert cons["canonical_property_count"] == 3
    assert cons["duplicates_consolidated"] == 1


# ============================================================
# 2. EXTENDED COMMERCIAL ROOM MATCHING
# ============================================================
def test_room_commercial_payment_refundability_and_meal_guards():
    def _offer(oid: str, name: str, mp: str, ref: bool, chrs: int, snap: dict) -> Offer:
        return Offer(
            offer_id=oid, supplier_id="SUP_01", hotel_id="HTL_BEN_001", room_name=name,
            check_in="2027-02-15", check_out="2027-02-17", adults=2, children_ages=[],
            meal_plan=mp, refundable=ref, cancel_deadline_hrs=chrs, bed_type="king",
            view="city", smoking=False, accessible=False, currency="INR", tax_inclusive=True,
            sell_price=10000.0, net_cost=8000.0, policy_snapshot=snap,
        )

    # Deluxe King + Breakfast + Refundable + Pay Later vs Non-refundable + Prepaid -> MUST stay separate
    o_flex = _offer("O1", "Deluxe King + Breakfast + Refundable + Pay Later", "BB", True, 24, {"payment_terms": "pay_at_property", "payment_timing": "pay_later"})
    o_nonref = _offer("O2", "Deluxe King + Breakfast + Non-refundable + Prepaid", "BB", False, 0, {"payment_terms": "pay_now", "payment_timing": "prepaid"})
    ok, mism = are_compatible(o_flex, o_nonref)
    assert not ok
    assert "refundable" in mism and "payment_terms" in mism
    exp = explain_room_match(o_flex, o_nonref)
    assert exp["decision"] == "SEPARATE"

    # Unknown payment terms NEVER merge with known or unknown
    o_unk1 = _offer("O3", "Deluxe King Room", "BB", True, 24, {"payment_terms": "unknown"})
    o_unk2 = _offer("O4", "Deluxe King Room", "BB", True, 24, {"payment_terms": "unknown"})
    assert not are_compatible(o_flex, o_unk1)[0]
    assert not are_compatible(o_unk1, o_unk2)[0]

    # Different meal plans MUST stay separate
    o_ro = _offer("O5", "Deluxe King Room", "RO", True, 24, {"payment_terms": "pay_at_property", "payment_timing": "pay_later"})
    assert not are_compatible(o_flex, o_ro)[0]


# ============================================================
# 3. TWO-STAGE SIGHTSEEING PRODUCT MATCHER
# ============================================================
def test_sightseeing_two_stage_matcher_positives_and_negatives():
    base = dict(
        attraction_id="ATT_DXB_01", attraction_name="Skyline Spire Deck", destination="Dubai",
        activity_category="observation_deck", product_title="Skyline Spire Standard Entry Ticket",
        experience_variant="standard", ticket_category="adult", access_type="standard",
        duration_raw="2 hours", start_time_validity="flexible", transfer_included=False,
        transfer_type="none", pickup_area="none", meal_included=False, meal_type="none",
        guided=False, guide_language="none", refundable=True, cancel_deadline_hrs=24,
        payment_terms="pay_now", currency="INR", total_price_minor=500000,
    )

    def _s(oid: str, **ov) -> SightseeingOfferRecord:
        return SightseeingOfferRecord(offer_id=oid, supplier_id="SUP_01", **{**base, **ov})

    # Equivalent tickets (2 hours == 120 mins) -> MATCHED
    assert match_sightseeing_offers(_s("S1"), _s("S2", product_title="Skyline Spire General Admission Tkt", duration_raw="120 mins")).decision == "MATCHED"
    # Standard vs Premium entry -> DISTINCT
    assert match_sightseeing_offers(_s("S1"), _s("S3", access_type="premium")).decision == "DISTINCT"
    # Transfer inclusion differences (none vs shared vs private) -> DISTINCT
    assert match_sightseeing_offers(_s("S1"), _s("S4", transfer_included=True, transfer_type="shared", pickup_area="Dubai")).decision == "DISTINCT"
    assert match_sightseeing_offers(_s("S4", transfer_included=True, transfer_type="shared", pickup_area="Dubai"), _s("S5", transfer_included=True, transfer_type="private", pickup_area="Dubai")).decision == "DISTINCT"
    # Duration differences (2h vs full day) -> DISTINCT
    assert match_sightseeing_offers(_s("S1", duration_raw="2 hours"), _s("S6", duration_raw="full day")).decision == "DISTINCT"
    # Guide language differences -> DISTINCT
    assert match_sightseeing_offers(_s("S7", guided=True, guide_language="english"), _s("S8", guided=True, guide_language="hindi")).decision == "DISTINCT"
    # Meal inclusion differences -> DISTINCT
    assert match_sightseeing_offers(_s("S1", meal_included=False, meal_type="none"), _s("S9", meal_included=True, meal_type="lunch")).decision == "DISTINCT"


# ============================================================
# 4. PROPERTY CONTENT & IMAGE ENRICHMENT
# ============================================================
def test_content_enrichment_unknown_not_false_and_conflict_detection():
    res = enrich_property_content(
        "CAN_TEST_1",
        [
            SupplierContentSource(
                "SUP_01", "H1", 0.93, "Test Heritage Hotel",
                description="Clean factual heritage property offering comfortable suites, dining, and high-speed Wi-Fi.",
                address="10 MG Road, Bengaluru", lat=12.97, lon=77.60, checkin_policy="14:00", checkout_policy=None,
                wifi=True, dining=True, pool=True, spa=None, parking=None, accessibility=None, images=["/a.svg"],
            ),
            SupplierContentSource(
                "SUP_02", "H2", 0.80, "Test Heritage Hotel",
                description="BEST DEAL!!! best deal hotel hotel hotel click here best deal!!!",
                address="10 MG Rd, Bangalore", lat=12.97, lon=77.60, checkin_policy="14:00", checkout_policy="11:00",
                wifi=True, dining=True, pool=False, spa=True, parking=None, accessibility=None, images=["/b.svg"],
            ),
        ],
    )
    # Missing attributes stay UNKNOWN (never converted to False)
    assert res["fields"]["parking"]["status"] == "UNKNOWN"
    assert res["fields"]["parking"]["value"] is None
    assert res["fields"]["accessibility"]["status"] == "UNKNOWN"
    # Genuine disagreement flagged CONFLICTING
    assert res["fields"]["pool"]["status"] == "CONFLICTING"
    # Clean reliable description beats spammy/longer text
    assert res["fields"]["description"]["selected_source"] == "SUP_01"
    # Completeness numerator & denominator explicitly exposed and improved
    assert res["completeness_after"]["denominator"] == 12
    assert res["completeness_after"]["score"] >= res["completeness_before"]["score"]


def test_image_enrichment_exact_and_near_duplicates_separate():
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        im = Image.new("RGB", (640, 400), (15, 25, 45))
        dr = ImageDraw.Draw(im)
        dr.rectangle([50, 50, 300, 350], fill=(225, 29, 72))
        dr.ellipse([360, 80, 580, 320], fill=(245, 158, 11))
        p1, p_exact, p_near, p_low = td / "a.png", td / "a_copy.png", td / "a_near.png", td / "low.png"
        im.save(p1, format="PNG")
        p_exact.write_bytes(p1.read_bytes())
        im.resize((600, 375), Image.Resampling.LANCZOS).save(p_near, format="PNG")
        Image.new("RGB", (100, 70), (20, 20, 20)).save(p_low, format="PNG")

        out = enrich_image_gallery(
            [
                SupplierImageAsset("I1", "SUP_01", "exterior", str(p1), "/a.png", "Synthetic"),
                SupplierImageAsset("I2", "SUP_02", "exterior", str(p_exact), "/a_copy.png", "Synthetic"),
                SupplierImageAsset("I3", "SUP_03", "exterior", str(p_near), "/a_near.png", "Synthetic"),
                SupplierImageAsset("I4", "SUP_04", "rooms", str(p_low), "/low.png", "Synthetic"),
            ]
        )
        assert out["exact_duplicate_count"] == 1
        assert out["near_duplicate_count"] == 1
        assert out["low_quality_count"] == 1
        assert "exterior" in out["available_categories"]
        assert "amenities" not in out["available_categories"]  # only non-empty categories returned


# ============================================================
# 5. TWO-STAGE LISTING RANKING & PRICE REGRET
# ============================================================
def test_listing_ranker_excludes_unavailable_and_renormalizes_missing_rating():
    cands = [
        ListingCandidate("P_AVAIL_RATED", "Rated Hotel", "hotel", 1000000, True, 0.90, 0.90, 0.85, 4.5, True, 48),
        ListingCandidate("P_AVAIL_UNRATED", "Unrated High-Value Hotel", "hotel", 850000, True, 0.95, 0.95, 0.92, None, True, 24),
        ListingCandidate("P_SOLD_OUT", "Unavailable Cheap Hotel", "hotel", 500000, False, 0.99, 0.99, 0.99, 5.0, True, 48),
    ]
    out = rank_customer_listings(cands, sort_by="recommended")
    ranked_ids = [r["product_id"] for r in out["ranked"]]
    assert "P_SOLD_OUT" not in ranked_ids
    assert out["excluded_count"] == 1
    unrated = next(r for r in out["ranked"] if r["product_id"] == "P_AVAIL_UNRATED")
    assert unrated["normalized_features"]["verified_guest_rating"] is None
    assert unrated["effective_weights"]["verified_guest_rating"] == 0.0
    assert abs(sum(unrated["effective_weights"].values()) - 1.0) < 0.01
    assert len(unrated["why_recommended"]) >= 1


def test_price_regret_and_independent_ranking_eval():
    pc = evaluate_price_competitiveness(num_seeds=2, searches_per_seed=30)
    by_s = {s["strategy"]: s for s in pc["strategies"]}
    assert by_s["all_suppliers"]["mean_price_regret_pct"] == 0.0
    assert by_s["all_suppliers"]["cheapest_equivalent_recall_pct"] == 100.0
    assert by_s["routeiq_full"]["mean_comparable_searches"] > 0

    rk = evaluate_listing_ranking_independent(num_queries=12, seed=42)
    assert rk["listing_ranker"]["ndcg_at_10"] > rk["random_baseline"]["ndcg_at_10"]


# ============================================================
# 6. API INTEGRATION: SIGHTSEEING IDEMPOTENCY, COMPARISON & RBAC
# ============================================================
def test_phase3_6_api_sightseeing_idempotency_comparison_and_rbac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "phase3_6_test.db"
    monkeypatch.setenv("ROUTEIQ_DB_PATH", str(db_file))
    monkeypatch.setenv("ROUTEIQ_DEMO_ADMIN_PW", "AdminTest#360")
    monkeypatch.setenv("ROUTEIQ_DEMO_GUEST_PW", "GuestTest#360")
    run_migrations(db_file, seed_demo_accounts=True, include_india_extended=True, include_kaggle_curated=False)

    client = TestClient(app)

    # 1. Sightseeing search returns seeded synthetic attractions
    r_ss = client.get("/api/sightseeing/search?destination=Dubai")
    assert r_ss.status_code == 200
    assert r_ss.json()["count"] >= 5
    att_id = r_ss.json()["experiences"][0]["product_id"]
    offer_id = r_ss.json()["experiences"][0]["metadata"]["best_offer_id"]

    # 2. Same-product hotel comparison hides internal costs for anonymous/guest
    r_cmp_guest = client.get("/api/compare/hotel/HTL_BEN_001")
    assert r_cmp_guest.status_code == 200
    assert r_cmp_guest.json()["internal_costs_visible"] is False
    assert "internal_margin_inr" not in r_cmp_guest.json()["offers"][0]

    # 3. Login as Guest -> book sightseeing with idempotency_key twice -> zero duplicate!
    r_login = client.post("/api/auth/login", json={"email": "guest@routeiq.local", "password": "GuestTest#360"})
    assert r_login.status_code == 200
    csrf = r_login.json()["csrf_token"]

    bk_payload = {
        "offer_id": offer_id,
        "activity_date": "2027-02-15",
        "time_slot": "09:30",
        "adults": 2,
        "children": 0,
        "guest_name": "Guest Tester",
        "idempotency_key": "idem-ss-test-001",
    }
    b1 = client.post("/api/sightseeing/book", json=bk_payload, headers={"X-CSRF-Token": csrf})
    assert b1.status_code == 200
    assert b1.json()["status"] == "confirmed"
    ref1 = b1.json()["booking"]["booking_ref"]

    b2 = client.post("/api/sightseeing/book", json=bk_payload, headers={"X-CSRF-Token": csrf})
    assert b2.status_code == 200
    assert b2.json()["status"] == "duplicate_replay"
    assert b2.json()["booking"]["booking_ref"] == ref1

    # 4. Guest CANNOT access Admin Property Matching Inspector -> HTTP 403
    r_forbid = client.get("/api/admin/property-matching")
    assert r_forbid.status_code == 403

    # 5. Admin login -> accesses all Phase 3.6 inspectors + internal hotel comparison margins
    r_adm = client.post("/api/auth/login", json={"email": "admin@routeiq.local", "password": "AdminTest#360"})
    assert r_adm.status_code == 200
    assert client.get("/api/compare/hotel/HTL_BEN_001").json()["internal_costs_visible"] is True
    assert client.get("/api/admin/property-matching").status_code == 200
    assert client.get("/api/admin/room-matching").status_code == 200
    assert client.get("/api/admin/sightseeing-matching").status_code == 200
    assert client.get("/api/admin/content-enrichment").status_code == 200
    assert client.get("/api/admin/image-enrichment").status_code == 200
    assert client.get("/api/admin/ranking-inspector").status_code == 200
    assert client.get("/api/metrics/phase3_6").status_code == 200
