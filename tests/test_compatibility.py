from routeiq.dedup import COMPATIBILITY_FIELDS, are_compatible, deduplicate_offers
from routeiq.models import Offer


def _base_offer(**overrides) -> Offer:
    data = dict(
        offer_id="o1",
        supplier_id="SUP_01",
        hotel_id="HTL_001",
        check_in="2027-01-15",
        check_out="2027-01-17",
        adults=2,
        children_ages=[5],
        room_name="Deluxe King Room City View",
        canonical_room_group="grp_a",
        meal_plan="BB",
        refundable=True,
        cancel_deadline_hrs=24,
        bed_type="king",
        view="city",
        smoking=False,
        accessible=False,
        currency="INR",
        tax_inclusive=True,
        sell_price=140.0,
        net_cost=100.0,
    )
    data.update(overrides)
    return Offer(**data)


def test_all_14_compatibility_fields_present():
    assert len(COMPATIBILITY_FIELDS) == 14


def test_hard_compatibility_blocks_refundable_and_meal_mismatch():
    a = _base_offer(offer_id="a", meal_plan="BB", refundable=True)
    b = _base_offer(offer_id="b", meal_plan="RO", refundable=False, cancel_deadline_hrs=0)
    compat, mismatches = are_compatible(a, b)
    assert not compat
    assert "meal_plan" in mismatches
    assert "refundable" in mismatches

    res = deduplicate_offers([a, b], similarity_threshold=0.1, enforce_hard_compatibility=True)
    assert res.unique_clusters == 2
    assert res.incompatible_merge_count == 0
    assert res.blocked_incompatible_pairs == 1


def test_disabling_hard_compatibility_surfaces_incompatible_merge_counter():
    a = _base_offer(offer_id="a", meal_plan="BB", refundable=True)
    b = _base_offer(offer_id="b", meal_plan="RO", refundable=False)
    res = deduplicate_offers([a, b], similarity_threshold=0.1, enforce_hard_compatibility=False)
    assert res.unique_clusters == 1
    assert res.incompatible_merge_count == 1
