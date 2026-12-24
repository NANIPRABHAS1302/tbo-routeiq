"""Non-breaking TBO Sandbox Hotel API v2.1 Read-Only Adapter (Search & Connection Test).

Security & Reliability Invariants:
- Read-only: ONLY calls `POST {base_url}/Search` for search or connection tests.
  NEVER calls `Book` or `Cancel`.
- Strict 4.0-second timeout on all outbound `httpx` requests.
- Raw passwords and credentials are NEVER returned by `GET /api/tbo-settings` or
  emitted in error messages.
- Automatic zero-error fallback to RouteIQ's 1,651-hotel SQLite + synthetic supplier
  layer whenever disabled, unconfigured, timed out, or returning an error.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
import os
from pathlib import Path
import time
from typing import Any
import uuid

import httpx

from routeiq.models import Offer

REPO_ROOT = Path(__file__).resolve().parents[2]
LOCAL_ENV_PATH = REPO_ROOT / ".env"
TBO_TIMEOUT_SECONDS = 4.0
TBO_SUPPLIER_ID = "TBO_SANDBOX_LIVE"
DEFAULT_SAMPLE_HOTEL_CODE = "1345320"


@dataclass
class TBOConfig:
    base_url: str = ""
    username: str = ""
    password: str = ""
    enabled: bool = False
    last_check_status: str = "never_checked"
    last_latency_ms: float | None = None
    last_check_ok: bool | None = None

    @property
    def configured(self) -> bool:
        return bool(self.base_url.strip() and self.username.strip() and self.password.strip())

    @property
    def mode(self) -> str:
        return "live_sandbox" if (self.enabled and self.configured) else "synthetic_fallback"

    @property
    def status_badge(self) -> str:
        if not self.configured:
            return "NOT_CONFIGURED"
        if not self.enabled:
            return "SYNTHETIC_FALLBACK"
        if self.last_check_ok is True:
            return "LIVE_SANDBOX_CONNECTED"
        if self.last_check_ok is False:
            return "DEGRADED"
        return "SYNTHETIC_FALLBACK"


def _parse_bool(val: str | bool | None) -> bool:
    if isinstance(val, bool):
        return val
    return str(val or "").strip().lower() in {"1", "true", "yes", "on"}


def _read_local_dotenv(env_path: Path = LOCAL_ENV_PATH) -> dict[str, str]:
    parsed: dict[str, str] = {}
    if not env_path.exists() or not env_path.is_file():
        return parsed
    try:
        for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                parsed[key] = val
    except OSError:
        return {}
    return parsed


def load_tbo_config(env_path: Path = LOCAL_ENV_PATH) -> TBOConfig:
    """Initialize runtime TBOConfig from local `.env` (if present) with `os.environ` override."""
    file_env = _read_local_dotenv(env_path)

    def _get(key: str, default: str = "") -> str:
        if key in os.environ and os.environ[key] is not None:
            return str(os.environ[key]).strip()
        return str(file_env.get(key, default)).strip()

    return TBOConfig(
        base_url=_get("TBO_HOTEL_BASE_URL").rstrip("/"),
        username=_get("TBO_HOTEL_USERNAME"),
        password=_get("TBO_HOTEL_PASSWORD"),
        enabled=_parse_bool(_get("TBO_HOTEL_ENABLED", "false")),
    )


def persist_tbo_config_to_dotenv(cfg: TBOConfig, env_path: Path = LOCAL_ENV_PATH) -> bool:
    """Persist TBO settings to local git-ignored `.env` if writable; never modifies tracked files."""
    updates = {
        "TBO_HOTEL_BASE_URL": cfg.base_url.rstrip("/"),
        "TBO_HOTEL_USERNAME": cfg.username,
        "TBO_HOTEL_PASSWORD": cfg.password,
        "TBO_HOTEL_ENABLED": "true" if cfg.enabled else "false",
    }
    try:
        lines: list[str] = []
        if env_path.exists() and env_path.is_file():
            lines = env_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        seen: set[str] = set()
        new_lines: list[str] = []
        for line in lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                k = stripped.split("=", 1)[0].strip()
                if k in updates:
                    new_lines.append(f"{k}={updates[k]}")
                    seen.add(k)
                    continue
            new_lines.append(line)
        for k, v in updates.items():
            if k not in seen:
                new_lines.append(f"{k}={v}")
        env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        return True
    except OSError:
        return False


def mask_username(username: str) -> str:
    u = (username or "").strip()
    if not u:
        return ""
    if len(u) <= 3:
        return "*" * len(u)
    return f"{u[:2]}{'*' * max(3, len(u) - 4)}{u[-2:]}"


def redact_secrets(text: str, cfg: TBOConfig) -> str:
    out = str(text or "")
    for secret in (cfg.password, cfg.username):
        if secret and len(secret) >= 2:
            out = out.replace(secret, "[REDACTED]")
    return out


def get_tbo_settings_view(cfg: TBOConfig) -> dict[str, Any]:
    """Return redacted TBO settings view — NEVER includes raw password or raw username."""
    return {
        "enabled": bool(cfg.enabled),
        "configured": bool(cfg.configured),
        "base_url": cfg.base_url,
        "username_masked": mask_username(cfg.username),
        "mode": cfg.mode,
        "status_badge": cfg.status_badge,
        "last_check_status": cfg.last_check_status,
        "last_latency_ms": cfg.last_latency_ms,
    }


def _build_tbo_search_payload(
    *,
    hotel_codes: str = DEFAULT_SAMPLE_HOTEL_CODE,
    check_in: str | None = None,
    check_out: str | None = None,
    adults: int = 2,
    children_ages: list[int] | None = None,
    guest_nationality: str = "IN",
) -> dict[str, Any]:
    d_in = check_in or (date.today() + timedelta(days=14)).isoformat()
    d_out = check_out or (date.today() + timedelta(days=16)).isoformat()
    c_ages = [int(a) for a in (children_ages or [])]
    return {
        "CheckIn": d_in,
        "CheckOut": d_out,
        "HotelCodes": str(hotel_codes),
        "GuestNationality": guest_nationality,
        "PaxRooms": [
            {
                "Adults": max(1, int(adults)),
                "Children": len(c_ages),
                "ChildrenAges": c_ages,
            }
        ],
        "ResponseTime": 4.0,
        "IsDetailedResponse": False,
        "Filters": {"Refundable": False, "NoOfRooms": 1, "MealType": "All"},
    }


def test_tbo_connection(cfg: TBOConfig, *, sample_hotel_code: str = DEFAULT_SAMPLE_HOTEL_CODE) -> dict[str, Any]:
    """Perform a safe, read-only 4-second timeout httpx Basic Auth test against `{base_url}/Search`."""
    if not cfg.configured:
        cfg.last_check_ok = False
        cfg.last_check_status = "not_configured"
        cfg.last_latency_ms = None
        return {
            "ok": False,
            "status_code": 0,
            "latency_ms": 0.0,
            "status_badge": cfg.status_badge,
            "message": "TBO Sandbox credentials are not configured. Falling back to synthetic catalog.",
        }

    url = f"{cfg.base_url.rstrip('/')}/Search"
    payload = _build_tbo_search_payload(hotel_codes=sample_hotel_code)
    t0 = time.perf_counter()
    try:
        resp = httpx.post(
            url,
            json=payload,
            auth=(cfg.username, cfg.password),
            timeout=TBO_TIMEOUT_SECONDS,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
        )
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        cfg.last_latency_ms = latency_ms
        if 200 <= resp.status_code < 300:
            cfg.last_check_ok = True
            cfg.last_check_status = f"http_{resp.status_code}_ok"
            return {
                "ok": True,
                "status_code": resp.status_code,
                "latency_ms": latency_ms,
                "status_badge": cfg.status_badge,
                "message": f"Connected to TBO Sandbox Search endpoint (HTTP {resp.status_code}) in {latency_ms} ms.",
            }
        cfg.last_check_ok = False
        cfg.last_check_status = f"http_{resp.status_code}_error"
        return {
            "ok": False,
            "status_code": resp.status_code,
            "latency_ms": latency_ms,
            "status_badge": cfg.status_badge,
            "message": redact_secrets(
                f"TBO Sandbox returned HTTP {resp.status_code}; synthetic fallback remains active.",
                cfg,
            ),
        }
    except httpx.TimeoutException:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        cfg.last_check_ok = False
        cfg.last_latency_ms = latency_ms
        cfg.last_check_status = "timeout_fallback"
        return {
            "ok": False,
            "status_code": 504,
            "latency_ms": latency_ms,
            "status_badge": cfg.status_badge,
            "message": f"TBO Sandbox timed out after {TBO_TIMEOUT_SECONDS:.0f}s; synthetic fallback remains active.",
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        cfg.last_check_ok = False
        cfg.last_latency_ms = latency_ms
        cfg.last_check_status = "connection_error"
        return {
            "ok": False,
            "status_code": 502,
            "latency_ms": latency_ms,
            "status_badge": cfg.status_badge,
            "message": redact_secrets(
                f"TBO Sandbox unreachable ({type(exc).__name__}); synthetic fallback remains active.",
                cfg,
            ),
        }


test_tbo_connection.__test__ = False  # type: ignore[attr-defined]


def _normalize_meal_plan(raw: str | None) -> str:
    txt = str(raw or "").lower()
    if "all" in txt and "incl" in txt:
        return "AI"
    if "full" in txt:
        return "FB"
    if "half" in txt:
        return "HB"
    if "breakfast" in txt or "bed_and_breakfast" in txt or txt == "bb":
        return "BB"
    return "RO"


def search_tbo_hotels(
    cfg: TBOConfig,
    *,
    hotel_codes: str = DEFAULT_SAMPLE_HOTEL_CODE,
    check_in: str = "2027-02-15",
    check_out: str = "2027-02-17",
    adults: int = 2,
    children_ages: list[int] | None = None,
    currency: str = "INR",
) -> tuple[list[Offer], dict[str, Any]]:
    """Read-only TBO Hotel API v2.1 `/Search` adapter with automatic zero-error fallback.

    Returns `(normalized_offers, meta)` where `normalized_offers` have
    `supplier_id == "TBO_SANDBOX_LIVE"` and `policy_snapshot["supplier"] == "TBO_SANDBOX_LIVE"`.
    """
    if not cfg.enabled or not cfg.configured:
        return [], {
            "source": "synthetic_fallback",
            "reason": "disabled" if not cfg.enabled else "not_configured",
            "live_offers_count": 0,
        }

    url = f"{cfg.base_url.rstrip('/')}/Search"
    payload = _build_tbo_search_payload(
        hotel_codes=hotel_codes,
        check_in=check_in,
        check_out=check_out,
        adults=adults,
        children_ages=children_ages,
    )
    t0 = time.perf_counter()
    try:
        resp = httpx.post(
            url,
            json=payload,
            auth=(cfg.username, cfg.password),
            timeout=TBO_TIMEOUT_SECONDS,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
        )
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        cfg.last_latency_ms = latency_ms
        if not (200 <= resp.status_code < 300):
            cfg.last_check_ok = False
            cfg.last_check_status = f"http_{resp.status_code}_error"
            return [], {
                "source": "synthetic_fallback",
                "reason": f"http_{resp.status_code}",
                "latency_ms": latency_ms,
                "live_offers_count": 0,
            }

        body = resp.json()
        hotel_results = body.get("HotelResult") or body.get("Hotels") or []
        offers: list[Offer] = []
        for h_item in hotel_results:
            hcode = str(h_item.get("HotelCode") or hotel_codes)
            rooms = h_item.get("Rooms") or []
            for r_idx, room in enumerate(rooms):
                names = room.get("Name")
                room_name = names[0] if isinstance(names, list) and names else str(names or room.get("RoomName") or "Standard Room")
                total_fare = float(room.get("TotalFare") or room.get("TotalPrice") or 0.0)
                if total_fare <= 0:
                    continue
                total_tax = float(room.get("TotalTax") or 0.0)
                refundable = bool(room.get("IsRefundable", True))
                meal_plan = _normalize_meal_plan(room.get("MealType") or room.get("Inclusion"))
                cur = str(h_item.get("Currency") or room.get("Currency") or currency)
                offers.append(
                    Offer(
                        offer_id=f"tbo_{hcode}_{r_idx}_{uuid.uuid4().hex[:6]}",
                        supplier_id=TBO_SUPPLIER_ID,
                        hotel_id=hcode,
                        room_name=room_name,
                        check_in=check_in,
                        check_out=check_out,
                        adults=adults,
                        children_ages=list(children_ages or []),
                        meal_plan=meal_plan,
                        refundable=refundable,
                        cancel_deadline_hrs=24 if refundable else 0,
                        bed_type="king" if "king" in room_name.lower() else ("twin" if "twin" in room_name.lower() else "queen"),
                        view="city",
                        smoking=False,
                        accessible=False,
                        currency=cur,
                        tax_inclusive=True,
                        sell_price=round(total_fare + total_tax, 2),
                        net_cost=round(total_fare * 0.85, 2),
                        fees=round(total_tax, 2),
                        cancel_loss=0.0,
                        failure_cost=35.0,
                        p_book=0.30,
                        p_fail=0.05,
                        latency_ms=latency_ms,
                        policy_snapshot={
                            "supplier": TBO_SUPPLIER_ID,
                            "booking_code": str(room.get("BookingCode") or ""),
                            "meal_type_raw": str(room.get("MealType") or ""),
                            "read_only_sandbox": True,
                        },
                    )
                )

        cfg.last_check_ok = True
        cfg.last_check_status = "http_200_ok"
        return offers, {
            "source": "live_sandbox" if offers else "synthetic_fallback",
            "reason": "live_results_loaded" if offers else "empty_sandbox_results",
            "latency_ms": latency_ms,
            "live_offers_count": len(offers),
        }
    except (httpx.TimeoutException, Exception) as exc:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        cfg.last_check_ok = False
        cfg.last_latency_ms = latency_ms
        cfg.last_check_status = "timeout_fallback" if isinstance(exc, httpx.TimeoutException) else "connection_error"
        return [], {
            "source": "synthetic_fallback",
            "reason": cfg.last_check_status,
            "latency_ms": latency_ms,
            "live_offers_count": 0,
        }
