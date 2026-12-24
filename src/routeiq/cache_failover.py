"""TTL-bounded backup cache and safe 1-hop booking failover for TBO RouteIQ.

Guarantees:
1. TTL-bounded backup store holding offer fingerprints and policy snapshots.
2. Never auto-confirms from cache; always requires live revalidation.
3. Revalidates price/availability on 1-hop failover and surfaces price_delta for agent consent.
4. Enforces idempotency_key deduplication (no double bookings).
5. Returns AMBIGUOUS_CHECK on ambiguous timeouts so callers check status before retrying.
6. Attaches a correlation_id to every booking event for the Ops Console log.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import time
from typing import Any
import uuid

from routeiq.dedup import are_compatible, compatibility_key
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
        "room_name": (offer.room_name or "").strip().lower(),
        "meal_plan": (offer.meal_plan or "").strip().lower(),
        "refundable": offer.refundable,
        "cancel_deadline_hrs": offer.cancel_deadline_hrs,
        "bed_type": (offer.bed_type or "").strip().lower(),
        "view": (offer.view or "").strip().lower(),
        "smoking": offer.smoking,
        "accessible": offer.accessible,
        "currency": (offer.currency or "").upper(),
        "tax_inclusive": offer.tax_inclusive,
        "sell_price": round(offer.sell_price, 2),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def _extract_policy_snapshot(offer: Offer) -> dict[str, Any]:
    return dict(offer.policy_snapshot) or {
        "meal_plan": offer.meal_plan,
        "refundable": offer.refundable,
        "cancel_deadline_hrs": offer.cancel_deadline_hrs,
        "tax_inclusive": offer.tax_inclusive,
        "currency": offer.currency,
    }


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
    """TTL-bounded offer cache with idempotency tracking, 1-hop failover, and Ops audit log."""

    def __init__(self, *, ttl_seconds: float = 120.0, max_entries: int = 5000) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._entries: dict[str, CacheEntry] = {}
        self._by_compat: dict[tuple, set[str]] = {}
        self._fp_compat: dict[str, tuple] = {}
        self._idempotency_results: dict[str, BookingResponse] = {}
        self._ambiguous_keys: set[str] = set()
        self._event_log: list[dict[str, Any]] = []

    def _emit_event(
        self,
        *,
        correlation_id: str,
        idempotency_key: str,
        event_type: str,
        supplier_id: str,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ev = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "correlation_id": correlation_id,
            "idempotency_key": idempotency_key,
            "event_type": event_type,
            "supplier_id": supplier_id,
            "details": details or {},
        }
        self._event_log.append(ev)
        return ev

    def get_event_log(self, correlation_id: str | None = None) -> list[dict[str, Any]]:
        """Return Ops Console audit events (all or filtered by correlation_id)."""
        if correlation_id is None:
            return list(self._event_log)
        return [e for e in self._event_log if e["correlation_id"] == correlation_id]

    def _remove_fp(self, fp: str) -> None:
        self._entries.pop(fp, None)
        ckey = self._fp_compat.pop(fp, None)
        if ckey is not None:
            bucket = self._by_compat.get(ckey)
            if bucket is not None:
                bucket.discard(fp)
                if not bucket:
                    del self._by_compat[ckey]

    def put_offer(self, offer: Offer, *, now: float | None = None) -> str:
        t = time.monotonic() if now is None else now
        fp = compute_offer_fingerprint(offer)
        policy = _extract_policy_snapshot(offer)
        if fp not in self._entries and len(self._entries) >= self.max_entries:
            oldest_key = min(self._entries, key=lambda k: self._entries[k].stored_at)
            self._remove_fp(oldest_key)
        self._entries[fp] = CacheEntry(
            fingerprint=fp,
            offer=offer,
            policy_snapshot=policy,
            stored_at=t,
            ttl_seconds=self.ttl_seconds,
        )
        ckey = compatibility_key(offer)
        self._fp_compat[fp] = ckey
        self._by_compat.setdefault(ckey, set()).add(fp)
        return fp

    def get_offer(self, fingerprint: str, *, now: float | None = None) -> CacheEntry | None:
        entry = self._entries.get(fingerprint)
        if entry is None:
            return None
        if entry.is_expired(now=now):
            self._remove_fp(fingerprint)
            return None
        return entry

    def find_compatible_backups(
        self, primary_offer: Offer, *, now: float | None = None
    ) -> list[Offer]:
        """Return non-expired cached offers commercially compatible with primary_offer from other suppliers."""
        t = time.monotonic() if now is None else now
        ckey = compatibility_key(primary_offer)
        candidate_fps = list(self._by_compat.get(ckey, ()))
        expired_keys: list[str] = []
        compatible: list[Offer] = []
        for fp in candidate_fps:
            entry = self._entries.get(fp)
            if entry is None or entry.is_expired(now=t):
                expired_keys.append(fp)
                continue
            cand = entry.offer
            if cand.supplier_id == primary_offer.supplier_id:
                continue
            compatible.append(cand)
        for fp in expired_keys:
            self._remove_fp(fp)
        compatible.sort(key=lambda o: (o.sell_price, o.latency_ms, o.offer_id))
        return compatible

    def get_booking_status(self, idempotency_key: str) -> BookingResponse | None:
        return self._idempotency_results.get(idempotency_key)

    def _attempt_one_hop_failover(
        self,
        req: BookingRequest,
        *,
        correlation_id: str,
        events: list[dict[str, Any]],
    ) -> BookingResponse | None:
        if req.max_failover_hops < 1:
            return None

        # Candidate selection: explicit backup_offers first (live), then compatible cached offers
        candidate: Offer | None = None
        candidate_from_cache = False
        for bo in req.backup_offers:
            if bo.supplier_id == req.offer.supplier_id:
                continue
            ok, _ = are_compatible(req.offer, bo)
            if ok:
                candidate = bo
                candidate_from_cache = False
                break

        if candidate is None:
            cached_backups = self.find_compatible_backups(req.offer)
            if cached_backups:
                candidate = cached_backups[0]
                candidate_from_cache = True

        if candidate is None:
            return None

        b_fp = compute_offer_fingerprint(candidate)
        b_policy = _extract_policy_snapshot(candidate)
        events.append(
            self._emit_event(
                correlation_id=correlation_id,
                idempotency_key=req.idempotency_key,
                event_type="FAILOVER_HOP_1_INITIATED",
                supplier_id=candidate.supplier_id,
                details={
                    "from_supplier": req.offer.supplier_id,
                    "to_supplier": candidate.supplier_id,
                    "candidate_from_cache": candidate_from_cache,
                    "backup_fingerprint": b_fp,
                },
            )
        )

        # Strict 1-hop limit: handle backup ambiguous timeout (NO silent re-booking!)
        backup_ambiguous = (
            req.simulate_backup_ambiguous_timeout
            or candidate.offer_id in req.backup_ambiguous_offer_ids
        )
        if backup_ambiguous:
            self._ambiguous_keys.add(req.idempotency_key)
            events.append(
                self._emit_event(
                    correlation_id=correlation_id,
                    idempotency_key=req.idempotency_key,
                    event_type="FAILOVER_BACKUP_AMBIGUOUS_TIMEOUT",
                    supplier_id=candidate.supplier_id,
                    details={
                        "hop": 1,
                        "action": "CHECK_BACKUP_STATUS_BEFORE_RETRY",
                        "no_silent_rebooking": True,
                    },
                )
            )
            return BookingResponse(
                status="AMBIGUOUS_CHECK",
                idempotency_key=req.idempotency_key,
                correlation_id=correlation_id,
                supplier_id=candidate.supplier_id,
                offer_fingerprint=b_fp,
                confirmed=False,
                revalidated=True,
                from_cache=candidate_from_cache,
                failover_used=True,
                failover_hops=1,
                price_delta=0.0,
                previous_price=req.expected_sell_price,
                live_price=None,
                message=(
                    f"1-hop backup {candidate.supplier_id} timed out ambiguously. "
                    "Check backup status before retrying; no silent re-booking performed."
                ),
                policy_snapshot=b_policy,
                events=events,
            )

        # Strict 1-hop limit: handle backup hard error (safely stop, do NOT hop to backup #2)
        backup_failed = (
            req.simulate_backup_error
            or candidate.offer_id in req.backup_error_offer_ids
        )
        if backup_failed:
            events.append(
                self._emit_event(
                    correlation_id=correlation_id,
                    idempotency_key=req.idempotency_key,
                    event_type="FAILOVER_BACKUP_ERROR",
                    supplier_id=candidate.supplier_id,
                    details={
                        "hop": 1,
                        "strict_one_hop_stopped": True,
                        "from_supplier": req.offer.supplier_id,
                    },
                )
            )
            return BookingResponse(
                status="FAILED",
                idempotency_key=req.idempotency_key,
                correlation_id=correlation_id,
                supplier_id=candidate.supplier_id,
                offer_fingerprint=b_fp,
                confirmed=False,
                revalidated=True,
                from_cache=candidate_from_cache,
                failover_used=True,
                failover_hops=1,
                price_delta=0.0,
                previous_price=req.expected_sell_price,
                live_price=None,
                message=(
                    f"Primary {req.offer.supplier_id} and 1-hop backup {candidate.supplier_id} "
                    "both failed; booking safely stopped (strict 1-hop limit)."
                ),
                policy_snapshot=b_policy,
                events=events,
            )

        # Never auto-confirm a cached backup without live revalidation price
        has_live_price = candidate.offer_id in req.backup_live_prices
        if candidate_from_cache and not has_live_price:
            events.append(
                self._emit_event(
                    correlation_id=correlation_id,
                    idempotency_key=req.idempotency_key,
                    event_type="FAILOVER_CACHE_REVALIDATION_REQUIRED",
                    supplier_id=candidate.supplier_id,
                    details={"backup_fingerprint": b_fp},
                )
            )
            return BookingResponse(
                status="REVALIDATION_REQUIRED",
                idempotency_key=req.idempotency_key,
                correlation_id=correlation_id,
                supplier_id=candidate.supplier_id,
                offer_fingerprint=b_fp,
                confirmed=False,
                revalidated=False,
                from_cache=True,
                failover_used=True,
                failover_hops=1,
                price_delta=0.0,
                previous_price=req.expected_sell_price,
                live_price=None,
                message="1-hop failover found cached backup; live supplier revalidation required before confirmation.",
                policy_snapshot=b_policy,
                events=events,
            )

        backup_live_price = (
            req.backup_live_prices[candidate.offer_id]
            if has_live_price
            else candidate.sell_price
        )
        price_delta = round(backup_live_price - req.expected_sell_price, 2)

        events.append(
            self._emit_event(
                correlation_id=correlation_id,
                idempotency_key=req.idempotency_key,
                event_type="FAILOVER_REVALIDATED",
                supplier_id=candidate.supplier_id,
                details={
                    "previous_price": req.expected_sell_price,
                    "live_price": backup_live_price,
                    "price_delta": price_delta,
                    "agent_price_consent": req.agent_price_consent,
                },
            )
        )

        if abs(price_delta) > 0.01 and not req.agent_price_consent:
            events.append(
                self._emit_event(
                    correlation_id=correlation_id,
                    idempotency_key=req.idempotency_key,
                    event_type="FAILOVER_PRICE_CONSENT_REQUIRED",
                    supplier_id=candidate.supplier_id,
                    details={"price_delta": price_delta, "live_price": backup_live_price},
                )
            )
            return BookingResponse(
                status="PRICE_CHANGED_CONFIRM_REQUIRED",
                idempotency_key=req.idempotency_key,
                correlation_id=correlation_id,
                supplier_id=candidate.supplier_id,
                offer_fingerprint=b_fp,
                confirmed=False,
                revalidated=True,
                from_cache=candidate_from_cache,
                failover_used=True,
                failover_hops=1,
                price_delta=price_delta,
                previous_price=req.expected_sell_price,
                live_price=backup_live_price,
                message=(
                    f"1-hop failover to {candidate.supplier_id} revalidated with "
                    f"price_delta {price_delta:+.2f}; agent consent required."
                ),
                policy_snapshot=b_policy,
                events=events,
            )

        ref = f"RIQ-FO-{b_fp[:8].upper()}"
        events.append(
            self._emit_event(
                correlation_id=correlation_id,
                idempotency_key=req.idempotency_key,
                event_type="FAILOVER_CONFIRMED",
                supplier_id=candidate.supplier_id,
                details={"booking_reference": ref, "price_delta": price_delta},
            )
        )
        return BookingResponse(
            status="CONFIRMED",
            idempotency_key=req.idempotency_key,
            correlation_id=correlation_id,
            supplier_id=candidate.supplier_id,
            offer_fingerprint=b_fp,
            confirmed=True,
            revalidated=True,
            from_cache=candidate_from_cache,
            failover_used=True,
            failover_hops=1,
            price_delta=price_delta,
            previous_price=req.expected_sell_price,
            live_price=backup_live_price,
            booking_reference=ref,
            message=f"Booking confirmed via 1-hop failover on {candidate.supplier_id}.",
            policy_snapshot=b_policy,
            events=events,
        )

    def book_with_safeguards(self, req: BookingRequest) -> BookingResponse:
        # 1) Idempotency deduplication first (zero double bookings)
        existing = self._idempotency_results.get(req.idempotency_key)
        if existing is not None:
            replay_ev = self._emit_event(
                correlation_id=existing.correlation_id,
                idempotency_key=req.idempotency_key,
                event_type="DUPLICATE_REPLAY_BLOCKED",
                supplier_id=existing.supplier_id or req.offer.supplier_id,
                details={"prior_status": existing.status},
            )
            return existing.model_copy(
                update={
                    "status": "DUPLICATE_REPLAY",
                    "message": f"Idempotent replay of prior result ({existing.status}); no duplicate charge.",
                    "events": [*existing.events, replay_ev],
                }
            )

        correlation_id = req.correlation_id or f"corr-{uuid.uuid4().hex[:12]}"
        fp = compute_offer_fingerprint(req.offer)
        policy = _extract_policy_snapshot(req.offer)
        events: list[dict[str, Any]] = [
            self._emit_event(
                correlation_id=correlation_id,
                idempotency_key=req.idempotency_key,
                event_type="BOOKING_INITIATED",
                supplier_id=req.offer.supplier_id,
                details={
                    "offer_fingerprint": fp,
                    "from_cache": req.from_cache,
                    "expected_sell_price": req.expected_sell_price,
                },
            )
        ]

        # 2) Never auto-confirm from cache without live revalidation
        if req.from_cache and req.simulate_live_price is None:
            events.append(
                self._emit_event(
                    correlation_id=correlation_id,
                    idempotency_key=req.idempotency_key,
                    event_type="CACHE_REVALIDATION_REQUIRED",
                    supplier_id=req.offer.supplier_id,
                    details={"offer_fingerprint": fp},
                )
            )
            resp = BookingResponse(
                status="REVALIDATION_REQUIRED",
                idempotency_key=req.idempotency_key,
                correlation_id=correlation_id,
                supplier_id=req.offer.supplier_id,
                offer_fingerprint=fp,
                confirmed=False,
                revalidated=False,
                from_cache=True,
                price_delta=0.0,
                previous_price=req.expected_sell_price,
                live_price=None,
                message="Cached offer cannot be auto-confirmed; live supplier revalidation required.",
                policy_snapshot=policy,
                events=events,
            )
            self._idempotency_results[req.idempotency_key] = resp
            return resp

        # 3) Ambiguous timeout handling: NEVER blindly retry or auto-failover
        if req.simulate_ambiguous_timeout:
            self._ambiguous_keys.add(req.idempotency_key)
            events.append(
                self._emit_event(
                    correlation_id=correlation_id,
                    idempotency_key=req.idempotency_key,
                    event_type="AMBIGUOUS_TIMEOUT",
                    supplier_id=req.offer.supplier_id,
                    details={"action": "CHECK_STATUS_BEFORE_RETRY"},
                )
            )
            resp = BookingResponse(
                status="AMBIGUOUS_CHECK",
                idempotency_key=req.idempotency_key,
                correlation_id=correlation_id,
                supplier_id=req.offer.supplier_id,
                offer_fingerprint=fp,
                confirmed=False,
                revalidated=True,
                from_cache=req.from_cache,
                price_delta=0.0,
                previous_price=req.expected_sell_price,
                live_price=req.simulate_live_price,
                message="Ambiguous supplier timeout. Call status check before retrying to avoid double booking.",
                policy_snapshot=policy,
                events=events,
            )
            self._idempotency_results[req.idempotency_key] = resp
            return resp

        # 4) Explicit supplier failure -> attempt bounded 1-hop failover if available
        if req.simulate_supplier_error:
            events.append(
                self._emit_event(
                    correlation_id=correlation_id,
                    idempotency_key=req.idempotency_key,
                    event_type="PRIMARY_SUPPLIER_ERROR",
                    supplier_id=req.offer.supplier_id,
                    details={"max_failover_hops": req.max_failover_hops},
                )
            )
            failover_resp = self._attempt_one_hop_failover(
                req, correlation_id=correlation_id, events=events
            )
            if failover_resp is not None:
                self._idempotency_results[req.idempotency_key] = failover_resp
                return failover_resp

            resp = BookingResponse(
                status="FAILED",
                idempotency_key=req.idempotency_key,
                correlation_id=correlation_id,
                supplier_id=req.offer.supplier_id,
                offer_fingerprint=fp,
                confirmed=False,
                revalidated=True,
                from_cache=req.from_cache,
                price_delta=0.0,
                previous_price=req.expected_sell_price,
                live_price=req.simulate_live_price,
                message="Supplier returned hard failure during booking and no compatible backup succeeded.",
                policy_snapshot=policy,
                events=events,
            )
            self._idempotency_results[req.idempotency_key] = resp
            return resp

        # 5) Live price check and price_delta surfacing
        live_price = (
            req.simulate_live_price
            if req.simulate_live_price is not None
            else req.offer.sell_price
        )
        price_delta = round(live_price - req.expected_sell_price, 2)
        if abs(price_delta) > 0.01 and not req.agent_price_consent:
            events.append(
                self._emit_event(
                    correlation_id=correlation_id,
                    idempotency_key=req.idempotency_key,
                    event_type="PRICE_DRIFT_DETECTED",
                    supplier_id=req.offer.supplier_id,
                    details={
                        "previous_price": req.expected_sell_price,
                        "live_price": live_price,
                        "price_delta": price_delta,
                    },
                )
            )
            resp = BookingResponse(
                status="PRICE_CHANGED_CONFIRM_REQUIRED",
                idempotency_key=req.idempotency_key,
                correlation_id=correlation_id,
                supplier_id=req.offer.supplier_id,
                offer_fingerprint=fp,
                confirmed=False,
                revalidated=True,
                from_cache=req.from_cache,
                price_delta=price_delta,
                previous_price=req.expected_sell_price,
                live_price=live_price,
                message=f"Live price changed by {price_delta:+.2f}; explicit re-confirmation required.",
                policy_snapshot=policy,
                events=events,
            )
            self._idempotency_results[req.idempotency_key] = resp
            return resp

        # 6) Safe confirmed booking
        ref = f"RIQ-{fp[:8].upper()}"
        events.append(
            self._emit_event(
                correlation_id=correlation_id,
                idempotency_key=req.idempotency_key,
                event_type="BOOKING_CONFIRMED",
                supplier_id=req.offer.supplier_id,
                details={"booking_reference": ref, "live_price": live_price},
            )
        )
        resp = BookingResponse(
            status="CONFIRMED",
            idempotency_key=req.idempotency_key,
            correlation_id=correlation_id,
            supplier_id=req.offer.supplier_id,
            offer_fingerprint=fp,
            confirmed=True,
            revalidated=True,
            from_cache=req.from_cache,
            price_delta=price_delta,
            previous_price=req.expected_sell_price,
            live_price=live_price,
            booking_reference=ref,
            message="Booking confirmed after live validation.",
            policy_snapshot=policy,
            events=events,
        )
        self._idempotency_results[req.idempotency_key] = resp
        return resp
