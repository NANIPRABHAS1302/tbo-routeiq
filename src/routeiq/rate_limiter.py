"""Per-supplier RPM (Requests Per Minute) token-bucket rate limiter."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import time
from typing import Callable


@dataclass
class _BucketState:
    supplier_id: str
    rpm_limit: int
    tokens: float
    last_refill: float
    window_timestamps: deque[float] = field(default_factory=deque)
    throttle_count: int = 0
    allowed_count: int = 0


class SupplierRateLimiter:
    """Token-bucket RPM limiter tracking live RPM, remaining quota, and throttle counts."""

    def __init__(
        self,
        supplier_ids: list[str] | None = None,
        *,
        default_rpm: int = 60,
        per_supplier_rpm: dict[str, int] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._clock = clock
        self._default_rpm = max(1, default_rpm)
        self._per_supplier_rpm = dict(per_supplier_rpm or {})
        now = self._clock()

        ids = supplier_ids if supplier_ids is not None else [f"SUP_{i + 1:02d}" for i in range(16)]
        self._buckets: dict[str, _BucketState] = {}
        for sid in ids:
            limit = max(1, self._per_supplier_rpm.get(sid, self._default_rpm))
            self._buckets[sid] = _BucketState(
                supplier_id=sid,
                rpm_limit=limit,
                tokens=float(limit),
                last_refill=now,
            )

    def _refill_and_prune(self, bucket: _BucketState, now: float) -> None:
        elapsed = max(0.0, now - bucket.last_refill)
        refill = elapsed * (bucket.rpm_limit / 60.0)
        bucket.tokens = min(float(bucket.rpm_limit), bucket.tokens + refill)
        bucket.last_refill = now

        cutoff = now - 60.0
        while bucket.window_timestamps and bucket.window_timestamps[0] <= cutoff:
            bucket.window_timestamps.popleft()

    def has_quota(self, supplier_id: str, *, cost: float = 1.0) -> bool:
        """Check if `supplier_id` currently has enough tokens without consuming them."""
        now = self._clock()
        bucket = self._buckets.get(supplier_id)
        if bucket is None:
            return True
        self._refill_and_prune(bucket, now)
        return bucket.tokens >= cost

    def allow(self, supplier_id: str, *, cost: float = 1.0) -> bool:
        """Attempt to consume `cost` tokens for `supplier_id`."""
        now = self._clock()
        bucket = self._buckets.get(supplier_id)
        if bucket is None:
            limit = max(1, self._per_supplier_rpm.get(supplier_id, self._default_rpm))
            bucket = _BucketState(
                supplier_id=supplier_id,
                rpm_limit=limit,
                tokens=float(limit),
                last_refill=now,
            )
            self._buckets[supplier_id] = bucket

        self._refill_and_prune(bucket, now)
        if bucket.tokens >= cost:
            bucket.tokens -= cost
            bucket.window_timestamps.append(now)
            bucket.allowed_count += 1
            return True

        bucket.throttle_count += 1
        return False

    def get_status(self, supplier_id: str) -> dict[str, float | int | str]:
        now = self._clock()
        bucket = self._buckets[supplier_id]
        self._refill_and_prune(bucket, now)
        return {
            "supplier_id": supplier_id,
            "rpm_limit": bucket.rpm_limit,
            "live_rpm": len(bucket.window_timestamps),
            "remaining_quota": round(bucket.tokens, 2),
            "allowed_count": bucket.allowed_count,
            "throttle_count": bucket.throttle_count,
        }

    def snapshot(self) -> list[dict[str, float | int | str]]:
        return [self.get_status(sid) for sid in sorted(self._buckets)]
