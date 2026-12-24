"""Step 2 Safety Test Suite: Independent Dedup Holdout + Hardened Backup Failover.

Holdout set is completely independent of the original 580 pairs in test_phase1_engine.py
and tests unseen templates across:
- Negation traps (non-refundable, no/without balcony, non-smoking/smoke-free,
  no/excluded breakfast, windowless, non-ac)
- View & room-tier conflicts (full vs partial ocean view, panoramic vs obstructed,
  side sea vs direct oceanfront, mountain vs courtyard, wing vs tower, loft vs duplex)
- Unknown / missing commercial status fields (None, '', 'unknown', 'unspecified', 'n/a')
- Payment & policy edge cases (prepaid vs pay_at_hotel, missing payment_terms,
  children_ages permutations & mismatches, accessibility text-only)
- Genuine unseen paraphrases (true duplicates)

Hardened 1-hop failover tests cover:
- Primary fail + backup fail (strict 1-hop limit — never hops to backup #2)
- Primary fail + backup ambiguous timeout (AMBIGUOUS_CHECK, zero silent re-booking)
- Primary fail + backup reprice upward & downward (explicit price_delta consent gate)
- Idempotent replay after backup failure / timeout / reprice
"""

from __future__ import annotations

from routeiq.cache_failover import FailoverCacheStore
from routeiq.dedup import are_compatible, deduplicate_offers
from routeiq.models import BookingRequest, Offer


def _make_offer(**overrides) -> Offer:
    base = dict(
        offer_id="h_a",
        supplier_id="SUP_01",
        hotel_id="HTL_HOLDOUT_01",
        check_in="2027-06-10",
        check_out="2027-06-12",
        adults=2,
        children_ages=[],
        room_name="Deluxe King Room",
        canonical_room_group="grp_base",
        meal_plan="BB",
        refundable=True,
        cancel_deadline_hrs=24,
        bed_type="king",
        view="city",
        smoking=False,
        accessible=False,
        currency="INR",
        tax_inclusive=True,
        sell_price=14500.0,
        net_cost=11200.0,
        fees=320.0,
        cancel_loss=180.0,
        failure_cost=650.0,
        p_book=0.30,
        p_fail=0.08,
    )
    base.update(overrides)
    return Offer(**base)


def build_independent_holdout_pairs() -> list[tuple[str, Offer, Offer, bool]]:
    """Return independent holdout pairs: (case_name, offer_a, offer_b, should_merge)."""
    pairs: list[tuple[str, Offer, Offer, bool]] = []

    # 1) Negation traps (identical structured fields, contradictory text) — MUST NOT merge
    negation_traps = [
        ("neg_nonrefundable_vs_refundable", "Premier King Refundable", "Premier King Non-Refundable"),
        ("neg_nonref_attached", "Classic Queen Ref", "Classic Queen NonRef"),
        ("neg_no_breakfast_vs_breakfast", "Executive King Breakfast Included", "Executive King No Breakfast"),
        ("neg_excl_breakfast", "Superior Twin w/ Breakfast", "Superior Twin Excl. Breakfast"),
        ("neg_room_only_text", "Standard King with Breakfast", "Standard King Room Only"),
        ("neg_no_balcony", "Luxury King with Balcony", "Luxury King No Balcony"),
        ("neg_without_balcony", "Grand Queen Balcony", "Grand Queen Without Balcony"),
        ("neg_balconyless", "Premier Twin Balcony", "Premier Twin Balconyless"),
        ("neg_nonsmoking_vs_smoking", "Superior King Non-Smoking", "Superior King Smoking"),
        ("neg_smokefree_vs_smoking", "Classic Double Smoke-Free", "Classic Double Smoking"),
        ("neg_windowless_vs_window", "Standard Queen with Window", "Standard Queen Windowless"),
        ("neg_non_ac_vs_ac", "Budget Twin Air Conditioned", "Budget Twin Non-AC"),
        ("neg_accessible_rollin", "Deluxe King Roll-In Shower", "Deluxe King Room"),
        ("neg_wheelchair_vs_plain", "Superior Queen Wheelchair Room", "Superior Queen Room"),
    ]
    for idx, (name, ra, rb) in enumerate(negation_traps):
        pairs.append((
            name,
            _make_offer(offer_id=f"neg_a_{idx}", hotel_id=f"H_NEG_{idx}", room_name=ra, canonical_room_group=f"neg_g1_{idx}"),
            _make_offer(offer_id=f"neg_b_{idx}", supplier_id="SUP_02", hotel_id=f"H_NEG_{idx}", room_name=rb, canonical_room_group=f"neg_g2_{idx}"),
            False,
        ))

    # 2) View & room-tier / location qualifier conflicts — MUST NOT merge
    view_tier_traps = [
        ("view_full_vs_partial_ocean", "ocean", "Premier King Full Ocean View", "Premier King Partial Ocean View"),
        ("view_panoramic_vs_obstructed", "sea", "Deluxe King Panoramic Sea View", "Deluxe King Obstructed Sea View"),
        ("view_direct_vs_side_ocean", "ocean", "Suite King Direct Oceanfront", "Suite King Side Ocean View"),
        ("view_limited_vs_front", "beach", "Club Queen Limited Beach View", "Club Queen Front Beach View"),
        ("view_interior_vs_street", "city", "Classic Twin Interior View", "Classic Twin Street View"),
        ("view_mountain_vs_courtyard_text", "garden", "Superior King Mountain View", "Superior King Courtyard View"),
        ("tier_wing_vs_tower", "city", "Deluxe King Garden Wing", "Deluxe King Main Tower"),
        ("tier_loft_vs_duplex", "city", "Premier King Loft", "Premier King Duplex"),
        ("tier_bungalow_vs_chalet", "garden", "Luxury King Bungalow", "Luxury King Chalet"),
        ("tier_cabana_vs_pavilion", "pool", "Poolside King Cabana", "Poolside King Pavilion"),
        ("tier_kitchen_vs_plain", "city", "Executive King with Kitchenette", "Executive King Room"),
        ("tier_butler_vs_plain", "city", "Royal Suite with Butler", "Royal Suite"),
        ("tier_plunge_vs_jacuzzi", "garden", "Luxury Villa Plunge Pool", "Luxury Villa Jacuzzi"),
        ("tier_high_vs_ground_floor", "city", "Deluxe King High Floor", "Deluxe King Ground Floor"),
    ]
    for idx, (name, vw, ra, rb) in enumerate(view_tier_traps):
        pairs.append((
            name,
            _make_offer(offer_id=f"vt_a_{idx}", hotel_id=f"H_VT_{idx}", view=vw, room_name=ra, canonical_room_group=f"vt_g1_{idx}"),
            _make_offer(offer_id=f"vt_b_{idx}", supplier_id="SUP_02", hotel_id=f"H_VT_{idx}", view=vw, room_name=rb, canonical_room_group=f"vt_g2_{idx}"),
            False,
        ))

    # 3) Unknown / missing commercial status fields — NEVER silently merge!
    unknown_traps = [
        ("unk_smoking_none_vs_false", {"smoking": None}, {"smoking": False}),
        ("unk_smoking_both_none", {"smoking": None}, {"smoking": None}),
        ("unk_refundable_none_vs_true", {"refundable": None}, {"refundable": True}),
        ("unk_refundable_both_none", {"refundable": None}, {"refundable": None}),
        ("unk_meal_unknown_vs_bb", {"meal_plan": "unknown"}, {"meal_plan": "BB"}),
        ("unk_meal_both_unknown", {"meal_plan": "unknown"}, {"meal_plan": "unknown"}),
        ("unk_meal_none_vs_ro", {"meal_plan": None}, {"meal_plan": "RO"}),
        ("unk_view_empty_vs_city", {"view": ""}, {"view": "city"}),
        ("unk_view_na_both", {"view": "N/A"}, {"view": "n/a"}),
        ("unk_bed_unspecified", {"bed_type": "unspecified"}, {"bed_type": "king"}),
        ("unk_cancel_hrs_none", {"cancel_deadline_hrs": None}, {"cancel_deadline_hrs": 24}),
        ("unk_tax_none_vs_true", {"tax_inclusive": None}, {"tax_inclusive": True}),
        ("unk_accessible_none", {"accessible": None}, {"accessible": False}),
        ("unk_currency_tbd", {"currency": "TBD"}, {"currency": "INR"}),
    ]
    for idx, (name, mut_a, mut_b) in enumerate(unknown_traps):
        pairs.append((
            name,
            _make_offer(offer_id=f"unk_a_{idx}", hotel_id=f"H_UNK_{idx}", canonical_room_group=f"unk_g1_{idx}", **mut_a),
            _make_offer(offer_id=f"unk_b_{idx}", supplier_id="SUP_02", hotel_id=f"H_UNK_{idx}", canonical_room_group=f"unk_g2_{idx}", **mut_b),
            False,
        ))

    # 4) Payment & policy edge cases — MUST NOT merge on mismatch
    policy_traps = [
        ("pay_prepaid_vs_hotel", {"policy_snapshot": {"payment_terms": "prepaid"}}, {"policy_snapshot": {"payment_terms": "pay_at_hotel"}}),
        ("pay_now_vs_missing", {"policy_snapshot": {"payment_terms": "pay_now"}}, {"policy_snapshot": {}}),
        ("pay_unknown_vs_prepaid", {"policy_snapshot": {"payment_terms": "unknown"}}, {"policy_snapshot": {"payment_terms": "prepaid"}}),
        ("child_age_mismatch", {"children_ages": [3, 9]}, {"children_ages": [3, 10]}),
        ("child_count_mismatch", {"children_ages": [5]}, {"children_ages": [5, 5]}),
        ("cancel_deadline_diff", {"cancel_deadline_hrs": 24}, {"cancel_deadline_hrs": 48}),
    ]
    for idx, (name, mut_a, mut_b) in enumerate(policy_traps):
        pairs.append((
            name,
            _make_offer(offer_id=f"pol_a_{idx}", hotel_id=f"H_POL_{idx}", canonical_room_group=f"pol_g1_{idx}", **mut_a),
            _make_offer(offer_id=f"pol_b_{idx}", supplier_id="SUP_02", hotel_id=f"H_POL_{idx}", canonical_room_group=f"pol_g2_{idx}", **mut_b),
            False,
        ))

    # 5) Genuine unseen paraphrases & equivalent policy/child-age permutations — SHOULD merge
    true_dups = [
        ("dup_guestroom_cityscape", {}, {}, "King Size Deluxe Guestroom - Cityscape", "Deluxe 1 King Bed Guest Room Cityscape"),
        ("dup_oceanview_balc", {"view": "ocean"}, {"view": "ocean"}, "Executive Suite Oceanview w/ Balcony", "Exec Ste Ocean View with Balc"),
        ("dup_seaview_terrace", {"view": "sea"}, {"view": "sea"}, "Premier Queen Seaview Terrace Rm", "Prem Qn Sea View Terr Room"),
        ("dup_child_ages_permuted", {"children_ages": [9, 3]}, {"children_ages": [3, 9]}, "Family King Suite Garden View", "Fam Kng Ste Garden Vw"),
        ("dup_same_payment_terms", {"policy_snapshot": {"payment_terms": "prepaid"}}, {"policy_snapshot": {"payment_terms": "PREPAID"}}, "Superior Twin Room City View", "Sup Twn Rm City Vw"),
        ("dup_nonsmoking_both", {"smoking": False}, {"smoking": False}, "Deluxe King Non-Smoking Room", "DLX King Smoke-Free Rm"),
        ("dup_nonref_both", {"refundable": False, "cancel_deadline_hrs": 0}, {"refundable": False, "cancel_deadline_hrs": 0}, "Classic Queen Non-Refundable Rate", "Classic Qn NonRef"),
        ("dup_breakfast_incl_both", {"meal_plan": "BB"}, {"meal_plan": "BB"}, "Standard King w/ Breakfast", "Std Kng with Bfast"),
        ("dup_jr_suite_pool", {"view": "pool"}, {"view": "pool"}, "Junior Suite King Pool View", "Jr Ste Kng Pool Vw"),
        ("dup_presidential_panoramic", {"view": "ocean"}, {"view": "ocean"}, "Presidential Suite Panoramic Ocean View", "Pres Ste Panoramic Oceanview"),
    ]
    for idx, (name, mut_a, mut_b, ra, rb) in enumerate(true_dups):
        pairs.append((
            name,
            _make_offer(offer_id=f"dup_a_{idx}", hotel_id=f"H_DUP_{idx}", room_name=ra, canonical_room_group=f"dup_grp_{idx}", **mut_a),
            _make_offer(offer_id=f"dup_b_{idx}", supplier_id="SUP_02", hotel_id=f"H_DUP_{idx}", room_name=rb, canonical_room_group=f"dup_grp_{idx}", **mut_b),
            True,
        ))

    return pairs


def test_independent_holdout_dedup_precision_recall_and_zero_false_merges():
    pairs = build_independent_holdout_pairs()
    assert len(pairs) == 58  # 48 negative traps + 10 unseen true duplicates

    tp = fp = fn = tn = 0
    failed_cases: list[str] = []

    for name, a, b, should_merge in pairs:
        res = deduplicate_offers([a, b], enforce_hard_compatibility=True)
        predicted_merge = res.unique_clusters == 1
        if predicted_merge and should_merge:
            tp += 1
        elif predicted_merge and not should_merge:
            fp += 1
            failed_cases.append(f"FALSE_MERGE: {name}")
        elif (not predicted_merge) and should_merge:
            fn += 1
            failed_cases.append(f"MISSED_DUP: {name}")
        else:
            tn += 1

    precision = tp / (tp + fp) if (tp + fp) > 0 else 1.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 1.0

    assert fp == 0, f"Zero false merges required on holdout! Failures: {failed_cases}"
    assert precision == 1.0
    assert recall == 1.0, f"Missed true duplicates: {failed_cases}"
    assert tn == 48


def test_unknown_commercial_fields_never_compatible():
    a = _make_offer(offer_id="u1", smoking=None)
    b = _make_offer(offer_id="u2", supplier_id="SUP_02", smoking=False)
    ok, reasons = are_compatible(a, b)
    assert ok is False
    assert "smoking_unknown" in reasons

    c = _make_offer(offer_id="u3", supplier_id="SUP_03", smoking=None)
    ok_both_unk, reasons_both = are_compatible(a, c)
    assert ok_both_unk is False
    assert "smoking_unknown" in reasons_both


def test_hardened_failover_backup_also_fails_enforces_strict_one_hop():
    store = FailoverCacheStore(ttl_seconds=120.0)
    primary = _make_offer(offer_id="p_1", supplier_id="SUP_01", sell_price=14500.0)
    backup_1 = _make_offer(offer_id="b_1", supplier_id="SUP_02", sell_price=14500.0)
    backup_2 = _make_offer(offer_id="b_2", supplier_id="SUP_03", sell_price=14500.0)

    resp = store.book_with_safeguards(
        BookingRequest(
            idempotency_key="idem-bk-fail-1",
            correlation_id="corr-bk-fail-1",
            offer=primary,
            expected_sell_price=14500.0,
            simulate_supplier_error=True,
            simulate_backup_error=True,
            backup_offers=[backup_1, backup_2],
            max_failover_hops=1,
        )
    )
    # Must stop strictly at hop 1 on SUP_02 and NEVER touch SUP_03
    assert resp.status == "FAILED"
    assert resp.confirmed is False
    assert resp.failover_used is True
    assert resp.failover_hops == 1
    assert resp.supplier_id == "SUP_02"
    assert resp.correlation_id == "corr-bk-fail-1"
    ev_types = [e["event_type"] for e in resp.events]
    assert "PRIMARY_SUPPLIER_ERROR" in ev_types
    assert "FAILOVER_HOP_1_INITIATED" in ev_types
    assert "FAILOVER_BACKUP_ERROR" in ev_types
    assert not any(e["supplier_id"] == "SUP_03" for e in resp.events)

    # Idempotent replay must NOT re-attempt booking
    replay = store.book_with_safeguards(
        BookingRequest(
            idempotency_key="idem-bk-fail-1",
            correlation_id="corr-bk-fail-1",
            offer=primary,
            expected_sell_price=14500.0,
            simulate_supplier_error=True,
            backup_offers=[backup_1, backup_2],
        )
    )
    assert replay.status == "DUPLICATE_REPLAY"
    assert replay.confirmed is False


def test_hardened_failover_backup_ambiguous_timeout_no_silent_rebooking():
    store = FailoverCacheStore(ttl_seconds=120.0)
    primary = _make_offer(offer_id="p_2", supplier_id="SUP_01", sell_price=14500.0)
    backup_1 = _make_offer(offer_id="b_1", supplier_id="SUP_02", sell_price=14500.0)
    backup_2 = _make_offer(offer_id="b_2", supplier_id="SUP_03", sell_price=14500.0)

    resp = store.book_with_safeguards(
        BookingRequest(
            idempotency_key="idem-bk-amb-1",
            correlation_id="corr-bk-amb-1",
            offer=primary,
            expected_sell_price=14500.0,
            simulate_supplier_error=True,
            backup_ambiguous_offer_ids=["b_1"],
            backup_offers=[backup_1, backup_2],
            max_failover_hops=1,
        )
    )
    assert resp.status == "AMBIGUOUS_CHECK"
    assert resp.confirmed is False
    assert resp.failover_used is True
    assert resp.failover_hops == 1
    assert resp.supplier_id == "SUP_02"
    ev_types = [e["event_type"] for e in resp.events]
    assert "FAILOVER_BACKUP_AMBIGUOUS_TIMEOUT" in ev_types
    assert not any(e["supplier_id"] == "SUP_03" for e in resp.events)

    # Replay must return DUPLICATE_REPLAY, never silently re-book SUP_03
    replay = store.book_with_safeguards(
        BookingRequest(
            idempotency_key="idem-bk-amb-1",
            correlation_id="corr-bk-amb-1",
            offer=primary,
            expected_sell_price=14500.0,
            simulate_supplier_error=True,
            backup_offers=[backup_2],
        )
    )
    assert replay.status == "DUPLICATE_REPLAY"
    assert replay.confirmed is False


def test_hardened_failover_backup_reprice_up_and_down_consent_gate():
    store = FailoverCacheStore(ttl_seconds=120.0)
    primary = _make_offer(offer_id="p_3", supplier_id="SUP_01", sell_price=14500.0)
    backup = _make_offer(offer_id="b_3", supplier_id="SUP_02", sell_price=14500.0)

    # 1) Backup reprices upward (+920) without consent -> consent gate pauses confirmation
    r_up = store.book_with_safeguards(
        BookingRequest(
            idempotency_key="idem-rp-up-1",
            correlation_id="corr-rp-up-1",
            offer=primary,
            expected_sell_price=14500.0,
            simulate_supplier_error=True,
            backup_offers=[backup],
            backup_live_prices={"b_3": 15420.0},
            agent_price_consent=False,
        )
    )
    assert r_up.status == "PRICE_CHANGED_CONFIRM_REQUIRED"
    assert r_up.confirmed is False
    assert r_up.price_delta == 920.0
    assert r_up.failover_hops == 1
    assert any(e["event_type"] == "FAILOVER_PRICE_CONSENT_REQUIRED" for e in r_up.events)

    # 2) Explicit consent on new idempotency key -> CONFIRMED with exact delta
    r_ok = store.book_with_safeguards(
        BookingRequest(
            idempotency_key="idem-rp-up-2",
            correlation_id="corr-rp-up-1",
            offer=primary,
            expected_sell_price=14500.0,
            simulate_supplier_error=True,
            backup_offers=[backup],
            backup_live_prices={"b_3": 15420.0},
            agent_price_consent=True,
        )
    )
    assert r_ok.status == "CONFIRMED"
    assert r_ok.confirmed is True
    assert r_ok.price_delta == 920.0
    assert r_ok.booking_reference is not None

    # 3) Backup reprices downward (-300) without consent -> surfaces negative price_delta
    r_down = store.book_with_safeguards(
        BookingRequest(
            idempotency_key="idem-rp-down-1",
            correlation_id="corr-rp-down-1",
            offer=primary,
            expected_sell_price=14500.0,
            simulate_supplier_error=True,
            backup_offers=[backup],
            backup_live_prices={"b_3": 14200.0},
            agent_price_consent=False,
        )
    )
    assert r_down.status == "PRICE_CHANGED_CONFIRM_REQUIRED"
    assert r_down.price_delta == -300.0
    assert r_down.confirmed is False
