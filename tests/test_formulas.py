import math
from routeiq.models import Offer
from routeiq.ranker import compute_offer_score, rank_offers


def _make_offer(**overrides) -> Offer:
    base = dict(
        offer_id="o1",
        supplier_id="SUP_01",
        hotel_id="HTL_001",
        check_in="2027-01-15",
        check_out="2027-01-17",
        adults=2,
        children_ages=[],
        room_name="Deluxe King Room",
        meal_plan="BB",
        refundable=True,
        cancel_deadline_hrs=24,
        bed_type="king",
        view="city",
        smoking=False,
        accessible=False,
        currency="INR",
        tax_inclusive=True,
        sell_price=150.0,
        net_cost=100.0,
        fees=5.0,
        cancel_loss=2.0,
        failure_cost=20.0,
        p_book=0.4,
        p_fail=0.1,
    )
    base.update(overrides)
    return Offer(**base)


def test_exact_ranking_formula():
    # Score = P_book * ((1 - p_fail) * (sell_price - net_cost - fees - cancel_loss) - p_fail * failure_cost)
    score, base_score, penalty = compute_offer_score(
        p_book=0.4,
        p_fail=0.1,
        sell_price=150.0,
        net_cost=100.0,
        fees=5.0,
        cancel_loss=2.0,
        failure_cost=20.0,
    )
    expected = 0.4 * ((1.0 - 0.1) * (150.0 - 100.0 - 5.0 - 2.0) - 0.1 * 20.0)
    assert math.isclose(base_score, expected, rel_tol=1e-9)
    assert penalty == 0.0
    assert math.isclose(score, expected, rel_tol=1e-9)


def test_soft_premium_penalty_applied_above_threshold():
    score_no_pen, base_no_pen, pen_no = compute_offer_score(
        p_book=0.4,
        p_fail=0.1,
        sell_price=120.0,
        net_cost=90.0,
        fees=0.0,
        cancel_loss=0.0,
        failure_cost=10.0,
        anchor_price=100.0,
        max_premium_ratio=1.10,
        premium_penalty_per_ratio=25.0,
    )
    assert pen_no > 0.0
    assert score_no_pen < base_no_pen


def test_rank_offers_orders_descending():
    low = _make_offer(offer_id="low", p_book=0.1)
    high = _make_offer(offer_id="high", p_book=0.6)
    ranked = rank_offers([low, high], enable_soft_penalty=False)
    assert [r.offer_id for r in ranked] == ["high", "low"]
    assert ranked[0].rank == 1
    assert ranked[1].rank == 2
