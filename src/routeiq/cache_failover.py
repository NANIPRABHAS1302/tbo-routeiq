"""TTL-bounded backup cache and safe booking failover for TBO RouteIQ.

Guarantees:
1. TTL-bounded backup store holding offer fingerprints and policy snapshots.
2. Never auto-confirms from cache; always requires revalidation.
3. Surfaces price_delta on revalidation/price drift.
4. Enforces idempotency_key deduplication.
5. Returns AMBIGUOUS_CHECK on ambiguous timeouts so callers check status before retrying.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import time
from typing import Any

from routeiq.models import BookingRequest, BookingResponse, Offer


def compute_offer_fingerprint(offer: Offer) -> str:
    """Deterministic SHA-256 fingerprint of an offer's booking-critical attributes."""
    payload = {
        "supplier_id": offer.supplier_id,
        "hotel_id": offer.hotel_id,
        "check_in": offer.check_in,
        "check_out": offer.check_out,
        "adults": offer.adults,
        "children_ages": sorted(offer.children_ages),
        "room_name": offer.room_name.strip().lower(),
        "meal_plan": offer.meal_plan.strip().lower(),
        "refundable": offer.refundable,
        "cancel_deadline_hrs": offer.cancel_deadline_hrs,
        "bed_type": offer.bed_type.strip().lower(),
        "view": offer.view.strip().lower(),
        "smoking": offer.smoking,
        "accessible": offer.accessible,
        "currency": offer.currency.upper(),
        "tax_inclusive": offer.tax_inclusive,
        "sell_price": round(offer.sell_price, 2),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


@dataclass
class CacheEntry:
    fingerprint: str
    offer: Offer
    policy_snapshot: dict[str, Any]
    stored_at: float
    ttl_seconds: float

    def is_expired(self, now: float | None = None) -> bool:
        t = time.monotonic() if now is None else now
        return (t - self.stored_at) >= self.ttl_seconds


class FailoverCacheStore:
    """TTL-bounded offer cache with idempotency tracking and safe checkout state machine."""

    def __init__(self, *, ttl_seconds: float = 120.0, max_entries: int = 5000) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._entries: dict[str, CacheEntry] = {}
        self._idempotency_results: dict[str, BookingResponse] = {}
        self._ambiguous_keys: set[str] = set()

    def put_offer(self, offer: Offer, *, now: float | None = None) -> str:
        t = time.monotonic() if now is None else now
        fp = compute_offer_fingerprint(offer)
        policy = dict(offer.policy_snapshot) or {
            "meal_plan": offer.meal_plan,
            "refundable": offer.refundable,
            "cancel_deadline_hrs": offer.cancel_deadline_hrs,
            "tax_inclusive": offer.tax_inclusive,
            "currency": offer.currency,
        }
        if len(self._entries) >= self.max_entries:
            oldest_key = min(self._entries, key=lambda k: self._entries[k].stored_at)
            del self._entries[oldest_key]
        self._entries[fp] = CacheEntry(
            fingerprint=fp,
            offer=offer,
            policy_snapshot=policy,
            stored_at=t,
            ttl_seconds=self.ttl_seconds,
        )
        return fp

    def get_offer(self, fingerprint: str, *, now: float | None = None) -> CacheEntry | None:
        entry = self._entries.get(fingerprint)
        if entry is None:
            return None
        if entry.is_expired(now=now):
            del self._entries[fingerprint]
            return None
        return entry

    def get_booking_status(self, idempotency_key: str) -> BookingResponse | None:
        return self._idempotency_results.get(idempotency_key)

    def book_with_safeguards(self, req: BookingRequest) -> BookingResponse:
        # 1) Idempotency deduplication first
        existing = self._idempotency_results.get(req.idempotency_key)
        if existing is not None:
            return existing.model_copy(
                update={
                    "status": "DUPLICATE_REPLAY",
                    "message": f"Idempotent replay of prior result ({existing.status}); no duplicate charge.",
                }
            )

        fp = compute_offer_fingerprint(req.offer)
        policy = dict(req.offer.policy_snapshot) or {
            "meal_plan": req.offer.meal_plan,
            "refundable": req.offer.refundable,
            "cancel_deadline_hrs": req.offer.cancel_deadline_hrs,
            "tax_inclusive": req.offer.tax_inclusive,
            "currency": req.offer.currency,
        }

        # 2) Never auto-confirm from cache without live revalidation
        if req.from_cache and req.simulate_live_price is None:
            resp = BookingResponse(
                status="REVALIDATION_REQUIRED",
                idempotency_key=req.idempotency_key,
                offer_fingerprint=fp,
                confirmed=False,
                revalidated=False,
                from_cache=True,
                price_delta=0.0,
                previous_price=req.expected_sell_price,
                live_price=None,
                message="Cached offer cannot be auto-confirmed; live supplier revalidation required.",
                policy_snapshot=policy,
            )
            self._idempotency_results[req.idempotency_key] = resp
            return resp

        # 3) Ambiguous timeout handling: do NOT blindly retry
        if req.simulate_ambiguous_timeout:
            self._ambiguous_keys.add(req.idempotency_key)
            resp = BookingResponse(
                status="AMBIGUOUS_CHECK",
                idempotency_key=req.idempotency_key,
                offer_fingerprint=fp,
                confirmed=False,
                revalidated=True,
                from_cache=req.from_cache,
                price_delta=0.0,
                previous_price=req.expected_sell_price,
                live_price=req.simulate_live_price,
                message="Ambiguous supplier timeout. Call status check before retrying to avoid double booking.",
                policy_snapshot=policy,
            )
            self._idempotency_results[req.idempotency_key] = resp
            return resp

        # 4) Explicit supplier failure
        if req.simulate_supplier_error:
            resp = BookingResponse(
                status="FAILED",
                idempotency_key=req.idempotency_key,
                offer_fingerprint=fp,
                confirmed=False,
                revalidated=True,
                from_cache=req.from_cache,
                price_delta=0.0,
                previous_price=req.expected_sell_price,
                live_price=req.simulate_live_price,
                message="Supplier returned hard failure during booking.",
                policy_snapshot=policy,
            )
            self._idempotency_results[req.idempotency_key] = resp
            return resp

        # 5) Live price check and price_delta surfacing
        live_price = req.simulate_live_price if req.simulate_live_price is not None else req.offer.sell_price
        price_delta = round(live_price - req.expected_sell_price, 2)
        if abs(price_delta) > 0.01:
            resp = BookingResponse(
                status="PRICE_CHANGED_CONFIRM_REQUIRED",
                idempotency_key=req.idempotency_key,
                offer_fingerprint=fp,
                confirmed=False,
                revalidated=True,
                from_cache=req.from_cache,
                price_delta=price_delta,
                previous_price=req.expected_sell_price,
                live_price=live_price,
                message=f"Live price changed by {price_delta:+.2f}; explicit re-confirmation required.",
                policy_snapshot=policy,
            )
            self._idempotency_results[req.idempotency_key] = resp
            return resp

        # 6) Safe confirmed booking
        ref = f"RIQ-{fp[:8].upper()}"
        resp = BookingResponse(
            status="CONFIRMED",
            idempotency_key=req.idempotency_key,
            offer_fingerprint=fp,
            confirmed=True,
            revalidated=True,
            from_cache=req.from_cache,
            price_delta=0.0,
            previous_price=req.expected_sell_price,
            live_price=live_price,
            booking_reference=ref,
            message="Booking confirmed after live validation.",
            policy_snapshot=policy,
        )
        self._idempotency_results[req.idempotency_key] = resp
        return resp
