from routeiq.cache_failover import FailoverCacheStore
from routeiq.models import BookingRequest, Offer


def _sample_offer() -> Offer:
    return Offer(
        offer_id="o_fail_1",
        supplier_id="SUP_02",
        hotel_id="HTL_009",
        check_in="2027-02-01",
        check_out="2027-02-03",
        adults=2,
        children_ages=[],
        room_name="Standard Queen Room",
        meal_plan="RO",
        refundable=True,
        cancel_deadline_hrs=12,
        bed_type="queen",
        view="garden",
        smoking=False,
        accessible=False,
        currency="INR",
        tax_inclusive=True,
        sell_price=125.0,
        net_cost=95.0,
    )


def test_cache_never_auto_confirms():
    store = FailoverCacheStore(ttl_seconds=60.0)
    offer = _sample_offer()
    fp = store.put_offer(offer, now=100.0)
    assert store.get_offer(fp, now=120.0) is not None
    assert store.get_offer(fp, now=170.0) is None

    resp = store.book_with_safeguards(
        BookingRequest(
            idempotency_key="k_cache_1",
            offer=offer,
            expected_sell_price=125.0,
            from_cache=True,
        )
    )
    assert resp.status == "REVALIDATION_REQUIRED"
    assert resp.confirmed is False
    assert resp.revalidated is False


def test_price_delta_and_idempotency():
    store = FailoverCacheStore()
    offer = _sample_offer()
    r1 = store.book_with_safeguards(
        BookingRequest(
            idempotency_key="k_price_1",
            offer=offer,
            expected_sell_price=125.0,
            simulate_live_price=137.5,
        )
    )
    assert r1.status == "PRICE_CHANGED_CONFIRM_REQUIRED"
    assert r1.price_delta == 12.5
    assert r1.confirmed is False

    r2 = store.book_with_safeguards(
        BookingRequest(
            idempotency_key="k_price_1",
            offer=offer,
            expected_sell_price=125.0,
            simulate_live_price=137.5,
        )
    )
    assert r2.status == "DUPLICATE_REPLAY"


def test_ambiguous_timeout_returns_ambiguous_check():
    store = FailoverCacheStore()
    offer = _sample_offer()
    resp = store.book_with_safeguards(
        BookingRequest(
            idempotency_key="k_ambig_1",
            offer=offer,
            expected_sell_price=125.0,
            simulate_ambiguous_timeout=True,
        )
    )
    assert resp.status == "AMBIGUOUS_CHECK"
    assert resp.confirmed is False
    assert store.get_booking_status("k_ambig_1") is not None
