"""Scoped role API keys and resilient supplier API key manager."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Role = Literal["b2c", "admin", "executive"]

DEFAULT_ROLE_KEYS: dict[str, Role] = {
    "riq-b2c-demo-key": "b2c",
    "riq-admin-demo-key": "admin",
    "riq-exec-demo-key": "executive",
}


def verify_role_key(api_key: str, *, allowed_roles: set[Role] | None = None) -> Role | None:
    """Return the role if `api_key` is valid (and in `allowed_roles` if given), else None."""
    role = DEFAULT_ROLE_KEYS.get(api_key)
    if role is None:
        return None
    if allowed_roles is not None and role not in allowed_roles:
        return None
    return role


@dataclass
class SupplierKeyPair:
    supplier_id: str
    primary_key: str
    secondary_key: str
    active_slot: Literal["primary", "secondary"] = "primary"
    failover_count: int = 0
    last_error_code: int | None = None


class ResilientSupplierKeyManager:
    """Automatic primary -> secondary key failover on HTTP 401/429."""

    def __init__(self, key_pairs: dict[str, tuple[str, str]] | None = None) -> None:
        self._pairs: dict[str, SupplierKeyPair] = {}
        pairs = key_pairs or {
            f"SUP_{i + 1:02d}": (f"sup{i + 1:02d}-primary-key", f"sup{i + 1:02d}-secondary-key")
            for i in range(16)
        }
        for sid, (primary, secondary) in pairs.items():
            self._pairs[sid] = SupplierKeyPair(
                supplier_id=sid,
                primary_key=primary,
                secondary_key=secondary,
            )

    def get_active_key(self, supplier_id: str) -> str:
        pair = self._pairs[supplier_id]
        return pair.primary_key if pair.active_slot == "primary" else pair.secondary_key

    def report_http_status(self, supplier_id: str, status_code: int) -> bool:
        """Report an HTTP status from a supplier call.

        Triggers automatic primary -> secondary failover on 401 or 429.
        Returns True if a failover occurred.
        """
        pair = self._pairs[supplier_id]
        pair.last_error_code = status_code if status_code in (401, 429) else None
        if status_code in (401, 429) and pair.active_slot == "primary":
            pair.active_slot = "secondary"
            pair.failover_count += 1
            return True
        return False

    def reset_to_primary(self, supplier_id: str) -> None:
        pair = self._pairs[supplier_id]
        pair.active_slot = "primary"
        pair.last_error_code = None

    def get_state(self, supplier_id: str) -> dict[str, str | int | None]:
        pair = self._pairs[supplier_id]
        return {
            "supplier_id": pair.supplier_id,
            "active_slot": pair.active_slot,
            "failover_count": pair.failover_count,
            "last_error_code": pair.last_error_code,
        }
