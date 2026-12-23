"""Phase 1 core engine verification suite for TBO RouteIQ."""

from __future__ import annotations

import math
from pathlib import Path

from routeiq.cache_failover import FailoverCacheStore
from routeiq.dedup import deduplicate_offers
from routeiq.models import BookingRequest, Offer, SearchRequest
from routeiq.ranker import compute_offer_score, rank_offers
from routeiq.rate_limiter import SupplierRateLimiter
from routeiq.router import SupplierRouter
from routeiq.simulator import run_simulation


def _make_offer(**overrides) -> Offer:
    base = dict(
        offer_id="off_1",
        supplier_id="SUP_01",
        hotel_id="HTL_BLR_001",
        check_in="2027-03-10",
        check_out="2027-03-12",
        adults=2,
        children_ages=[],
        room_name="Deluxe King Room City View",
        canonical_room_group="deluxe_king_city_bb_ref",
        meal_plan="BB",
        refundable=True,
        cancel_deadline_hrs=24,
        bed_type="king",
        view="city",
        smoking=False,
        accessible=False,
        currency="INR",
        tax_inclusive=True,
        sell_price=160.0,
        net_cost=110.0,
        fees=5.0,
        cancel_loss=3.0,
        failure_cost=40.0,
        p_book=0.35,
        p_fail=0.10,
        anchor_price=150.0,
        latency_ms=130.0,
    )
    base.update(overrides)
    return Offer(**base)


def test_conditional_ev_no_negative_penalty_for_unbooked_offers():
    # Even with high p_fail, high failure_cost, and price above anchor cap,
    # an unbooked offer (p_book == 0) must yield exactly 0.0 (never negative).
    score, base_score, penalty = compute_offer_score(
        p_book=0.0,
        p_fail=0.95,
        sell_price=300.0,
        net_cost=100.0,
        fees=10.0,
        cancel_loss=5.0,
        failure_cost=250.0,
        anchor_price=120.0,
        max_premium_ratio=1.05,
        premium_penalty_per_ratio=50.0,
    )
    assert base_score == 0.0
    assert penalty == 0.0
    assert score == 0.0

    # Positive p_book must match exact conditional Expected Net Contribution formula
    s2, b2, p2 = compute_offer_score(
        p_book=0.25,
        p_fail=0.20,
        sell_price=200.0,
        net_cost=140.0,
        fees=6.0,
        cancel_loss=4.0,
        failure_cost=30.0,
    )
    expected = 0.25 * ((1.0 - 0.20) * (200.0 - 140.0 - 6.0 - 4.0) - 0.20 * 30.0)
    assert math.isclose(b2, expected, rel_tol=1e-9)
    assert math.isclose(s2, expected, rel_tol=1e-9)
    assert p2 == 0.0


def test_ranker_margin_floor_and_customer_price_cap_guardrails():
    good = _make_offer(offer_id="good", sell_price=150.0, net_cost=110.0, p_book=0.3)
    thin_margin = _make_offer(offer_id="thin", sell_price=116.0, net_cost=110.0, p_book=0.9)
    over_cap = _make_offer(offer_id="over_cap", sell_price=260.0, net_cost=110.0, p_book=0.9)

    ranked = rank_offers(
        [thin_margin, over_cap, good],
        min_margin_amount=15.0,
        min_margin_pct=0.10,
        customer_price_cap=200.0,
    )
    # Guardrail-compliant offer must rank #1 ahead of higher-EV guardrail violators
    assert ranked[0].offer_id == "good"
    assert ranked[0].margin_floor_passed is True
    assert ranked[0].price_cap_passed is True

    by_id = {r.offer_id: r for r in ranked}
    assert by_id["thin"].margin_floor_passed is False
    assert "MARGIN_FLOOR_AMOUNT_BREACH" in by_id["thin"].guardrail_flags
    assert by_id["over_cap"].price_cap_passed is False
    assert "CUSTOMER_PRICE_CAP_BREACH" in by_id["over_cap"].guardrail_flags

    filtered = rank_offers(
        [thin_margin, over_cap, good],
        min_margin_amount=15.0,
        customer_price_cap=200.0,
        exclude_guardrail_violations=True,
    )
    assert [r.offer_id for r in filtered] == ["good"]


def test_dedup_500_plus_synthetic_pairs_with_adversarial_near_misses_zero_false_merges():
    """Evaluate >500 synthetic room pairs including true duplicates, hard-attribute traps,
    and same-attribute adversarial near-misses. Must produce 0 false merges and 0 incompatible merges.
    """
    true_dup_variants = [
        ("Deluxe King Room City View", "DLX King Rm City View", "deluxe_king_city"),
        ("Superior Queen Room Garden View", "Sup Qn Rm Garden View", "superior_queen_garden"),
        ("Executive Suite Ocean View", "Exec Ste Ocean View", "executive_suite_ocean"),
        ("Standard Twin Room Pool View", "Std Twn Rm Pool View", "standard_twin_pool"),
        ("Junior Suite King Balcony", "Jr Ste King Balc", "junior_suite_king_balcony"),
    ]

    # Adversarial near-misses with IDENTICAL hard commercial attributes
    adversarial_text_pairs = [
        ("Deluxe King Room City View", "Executive King Room City View", "deluxe_king", "executive_king"),
        ("Deluxe King Room City View", "Superior King Room City View", "deluxe_king", "superior_king"),
        ("Deluxe King Room City View", "Deluxe King Room Balcony City View", "deluxe_king", "deluxe_king_balcony"),
        ("Junior Suite King Ocean View", "Presidential Suite King Ocean View", "jr_suite", "pres_suite"),
        ("Standard Queen Room Garden View", "Club Queen Room Garden View", "std_queen", "club_queen"),
        ("Premier Studio King City View", "Premier Suite King City View", "prem_studio", "prem_suite"),
        ("Classic Twin Room Pool View", "Family Twin Room Pool View", "classic_twin", "family_twin"),
        ("Deluxe King Room Terrace", "Deluxe King Room Jacuzzi", "deluxe_terrace", "deluxe_jacuzzi"),
        ("Luxury Villa King Garden", "Luxury Bungalow King Garden", "lux_villa", "lux_bungalow"),
        ("Deluxe King Corner Room", "Deluxe King Connecting Room", "deluxe_corner", "deluxe_connecting"),
    ]

    # Hard commercial attribute traps with IDENTICAL room names
    hard_attr_mutations = [
        {"meal_plan": "RO"},
        {"refundable": False},
        {"cancel_deadline_hrs": 72},
        {"bed_type": "twin"},
        {"view": "ocean"},
        {"smoking": True},
        {"accessible": True},
        {"currency": "USD"},
        {"tax_inclusive": False},
        {"adults": 3},
        {"children_ages": [7]},
        {"check_out": "2027-03-13"},
    ]

    total_pairs = 0
    total_true_dups = 0
    total_false_merges = 0
    total_incompatible_merges = 0
    total_incompatible_attempts = 0

    # 1) 200 true duplicate pairs (40 batches x 5 variants)
    for b in range(40):
        for idx, (name_a, name_b, grp) in enumerate(true_dup_variants):
            total_pairs += 1
            a = _make_offer(
                offer_id=f"td_a_{b}_{idx}",
                supplier_id="SUP_01",
                hotel_id=f"HTL_{b:03d}",
                room_name=name_a,
                canonical_room_group=grp,
            )
            b_off = _make_offer(
                offer_id=f"td_b_{b}_{idx}",
                supplier_id="SUP_02",
                hotel_id=f"HTL_{b:03d}",
                room_name=name_b,
                canonical_room_group=grp,
            )
            res = deduplicate_offers([a, b_off], enforce_hard_compatibility=True)
            total_true_dups += res.true_duplicate_count
            total_false_merges += res.false_merge_count
            total_incompatible_merges += res.incompatible_merge_count

    # 2) 200 adversarial near-miss pairs (20 batches x 10 adversarial pairs)
    for b in range(20):
        for idx, (name_a, name_b, grp_a, grp_b) in enumerate(adversarial_text_pairs):
            total_pairs += 1
            a = _make_offer(
                offer_id=f"adv_a_{b}_{idx}",
                supplier_id="SUP_01",
                hotel_id=f"HTL_ADV_{b:03d}",
                room_name=name_a,
                canonical_room_group=grp_a,
            )
            b_off = _make_offer(
                offer_id=f"adv_b_{b}_{idx}",
                supplier_id="SUP_02",
                hotel_id=f"HTL_ADV_{b:03d}",
                room_name=name_b,
                canonical_room_group=grp_b,
            )
            res = deduplicate_offers([a, b_off], enforce_hard_compatibility=True)
            total_false_merges += res.false_merge_count
            total_incompatible_merges += res.incompatible_merge_count
            assert res.unique_clusters == 2

    # 3) 180 hard commercial attribute trap pairs (15 batches x 12 attribute diffs)
    for b in range(15):
        for idx, mutation in enumerate(hard_attr_mutations):
            total_pairs += 1
            a = _make_offer(
                offer_id=f"hc_a_{b}_{idx}",
                supplier_id="SUP_01",
                hotel_id=f"HTL_HC_{b:03d}",
                canonical_room_group="base_grp",
            )
            b_off = _make_offer(
                offer_id=f"hc_b_{b}_{idx}",
                supplier_id="SUP_02",
                hotel_id=f"HTL_HC_{b:03d}",
                canonical_room_group="mutated_grp",
                **mutation,
            )
            res = deduplicate_offers([a, b_off], enforce_hard_compatibility=True)
            total_false_merges += res.false_merge_count
            total_incompatible_merges += res.incompatible_merge_count
            total_incompatible_attempts += res.incompatible_merge_attempts
            assert res.unique_clusters == 2

    assert total_pairs >= 580
    assert total_true_dups == 200
    assert total_false_merges == 0
    assert total_incompatible_merges == 0
    assert total_incompatible_attempts == 180


def test_idempotent_checkout_one_hop_failover_and_correlation_id():
    store = FailoverCacheStore(ttl_seconds=120.0)
    primary = _make_offer(offer_id="prim_1", supplier_id="SUP_01", sell_price=150.0)
    backup = _make_offer(offer_id="back_1", supplier_id="SUP_02", sell_price=158.0)
    store.put_offer(backup, now=100.0)

    # 1) Primary fails -> 1-hop failover to backup surfaces price_delta (+8.0) for agent consent
    r1 = store.book_with_safeguards(
        BookingRequest(
            idempotency_key="idem-fo-1",
            correlation_id="corr-ops-001",
            offer=primary,
            expected_sell_price=150.0,
            simulate_supplier_error=True,
            backup_offers=[backup],
            backup_live_prices={"back_1": 158.0},
            agent_price_consent=False,
        )
    )
    assert r1.status == "PRICE_CHANGED_CONFIRM_REQUIRED"
    assert r1.failover_used is True
    assert r1.failover_hops == 1
    assert r1.supplier_id == "SUP_02"
    assert r1.price_delta == 8.0
    assert r1.confirmed is False
    assert r1.revalidated is True
    assert r1.correlation_id == "corr-ops-001"
    assert len(r1.events) >= 3
    assert all(ev["correlation_id"] == "corr-ops-001" for ev in r1.events)

    # 2) Same idempotency_key replays without duplicate attempt
    r1_dup = store.book_with_safeguards(
        BookingRequest(
            idempotency_key="idem-fo-1",
            correlation_id="corr-ops-001",
            offer=primary,
            expected_sell_price=150.0,
            simulate_supplier_error=True,
            backup_offers=[backup],
            agent_price_consent=True,
        )
    )
    assert r1_dup.status == "DUPLICATE_REPLAY"
    assert r1_dup.correlation_id == "corr-ops-001"

    # 3) New idempotency_key with agent consent -> confirms via 1-hop failover
    r2 = store.book_with_safeguards(
        BookingRequest(
            idempotency_key="idem-fo-2",
            correlation_id="corr-ops-002",
            offer=primary,
            expected_sell_price=150.0,
            simulate_supplier_error=True,
            backup_offers=[backup],
            backup_live_prices={"back_1": 158.0},
            agent_price_consent=True,
        )
    )
    assert r2.status == "CONFIRMED"
    assert r2.confirmed is True
    assert r2.failover_used is True
    assert r2.failover_hops == 1
    assert r2.supplier_id == "SUP_02"
    assert r2.price_delta == 8.0
    assert r2.booking_reference is not None
    assert r2.correlation_id == "corr-ops-002"

    # 4) Ambiguous timeout NEVER auto-fails over (returns AMBIGUOUS_CHECK with correlation_id)
    r3 = store.book_with_safeguards(
        BookingRequest(
            idempotency_key="idem-amb-1",
            offer=primary,
            expected_sell_price=150.0,
            simulate_ambiguous_timeout=True,
            backup_offers=[backup],
        )
    )
    assert r3.status == "AMBIGUOUS_CHECK"
    assert r3.confirmed is False
    assert r3.failover_used is False
    assert r3.correlation_id.startswith("corr-")

    # Ops Console audit log contains correlation-linked events
    ops_events = store.get_event_log(correlation_id="corr-ops-002")
    assert len(ops_events) >= 4
    assert any(e["event_type"] == "FAILOVER_CONFIRMED" for e in ops_events)


def test_router_respects_rpm_circuit_breakers_and_contract_floors():
    supplier_ids = [f"SUP_{i + 1:02d}" for i in range(16)]
    now = [100.0]
    limiter = SupplierRateLimiter(
        supplier_ids=supplier_ids,
        default_rpm=50,
        per_supplier_rpm={"SUP_01": 1},
        clock=lambda: now[0],
    )
    priors = {sid: 0.99 - idx * 0.02 for idx, sid in enumerate(supplier_ids)}
    router = SupplierRouter(
        supplier_ids=supplier_ids,
        top_k=5,
        epsilon=0.80,  # should be bounded to max_epsilon=0.35
        max_epsilon=0.35,
        cooldown_failures_threshold=2,
        cooldown_steps=3,
        seed=7,
        priors=priors,
        rate_limiter=limiter,
        min_exposure_floors={"SUP_16": 0.25},
    )
    assert router.epsilon == 0.35

    req = SearchRequest(
        request_id="req_1",
        hotel_id="HTL_BLR_001",
        check_in="2027-03-10",
        check_out="2027-03-12",
    )

    # First call uses SUP_01's 1 RPM token and reserves SUP_16 via contractual exposure floor
    d1 = router.select_suppliers(req, strategy="lgbm_epsilon_greedy", step_idx=0)
    assert len(d1.selected_suppliers) == 5
    assert "SUP_01" in d1.selected_suppliers
    assert "SUP_16" in d1.selected_suppliers
    assert "CONTRACT_MIN_EXPOSURE_FLOOR" in d1.reason_codes["SUP_16"]

    # Trip circuit breaker on SUP_02 via 2 consecutive failures
    router.record_outcome(req, "SUP_02", success=False, latency_ms=1900.0, profit=-25.0, step_idx=0)
    router.record_outcome(req, "SUP_02", success=False, latency_ms=1900.0, profit=-25.0, step_idx=1)
    assert router.is_circuit_open("SUP_02") is True

    # Second call must skip SUP_01 (RPM_THROTTLED) and SUP_02 (CIRCUIT_BREAKER_OPEN)
    d2 = router.select_suppliers(req, strategy="lgbm_epsilon_greedy", step_idx=1)
    assert len(d2.selected_suppliers) == 5
    assert "SUP_01" not in d2.selected_suppliers
    assert "SUP_01" in d2.throttled_suppliers
    assert "RPM_THROTTLED" in d2.reason_codes["SUP_01"]
    assert "SUP_02" not in d2.selected_suppliers
    assert "SUP_02" in d2.circuit_open_suppliers
    assert "CIRCUIT_BREAKER_OPEN" in d2.reason_codes["SUP_02"]


def test_simulator_wires_rate_limiter_and_auth_key_failover(tmp_path: Path):
    payload = run_simulation(
        seed=42,
        num_suppliers=16,
        requests_per_scenario=40,
        scenarios=["peak_5x_timeouts", "room_traps", "checkout_chaos_ambiguous"],
        strategies=["all_suppliers", "lgbm_epsilon_greedy"],
        output_json=str(tmp_path / "metrics.json"),
        output_csv=str(tmp_path / "summary.csv"),
    )
    assert payload["synthetic"] is True
    rows = payload["results"]
    assert len(rows) == 6
    peak_all = next(
        r for r in rows if r["scenario"] == "peak_5x_timeouts" and r["strategy"] == "all_suppliers"
    )
    peak_riq = next(
        r
        for r in rows
        if r["scenario"] == "peak_5x_timeouts" and r["strategy"] == "lgbm_epsilon_greedy"
    )
    assert peak_riq["call_savings_pct"] > 50.0
    assert peak_all["key_failovers"] >= 1
    assert "rpm_throttled_calls" in peak_riq
    assert "failover_recoveries" in peak_riq

    room_riq = next(
        r for r in rows if r["scenario"] == "room_traps" and r["strategy"] == "lgbm_epsilon_greedy"
    )
    assert room_riq["incompatible_merge_count"] == 0
    assert room_riq["false_merge_count"] == 0
