"""Server-managed authentication, Argon2 password hashing, HttpOnly sessions, and CSRF protection.

Preserves backward compatibility with scoped API keys (`X-API-Key`) while providing full
account lifecycle management for guests, travel agents, hotel owners, administrators,
and executives.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
from typing import Any

from fastapi import Cookie, Header, HTTPException, Request, Response

from routeiq.db import DEFAULT_DB_PATH, get_connection

try:
    from argon2 import PasswordHasher
    from argon2.exceptions import VerifyMismatchError

    _ARGON2 = PasswordHasher(time_cost=2, memory_cost=65536, parallelism=2)
except Exception:  # pragma: no cover - fallback only if argon2 unavailable
    _ARGON2 = None
    VerifyMismatchError = Exception  # type: ignore[assignment,misc]

SESSION_COOKIE_NAME = "riq_session"
CSRF_COOKIE_NAME = "riq_csrf"
DEFAULT_SESSION_TTL_HOURS = 12

VALID_APP_ROLES: frozenset[str] = frozenset(
    {"guest", "travel_agent", "hotel_owner", "admin", "executive"}
)
PUBLIC_REGISTER_ROLES: frozenset[str] = frozenset({"guest", "travel_agent", "hotel_owner"})


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now().isoformat()


def hash_password(password: str) -> str:
    """Hash a password using Argon2id (or scrypt fallback). Never stores plaintext."""
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if _ARGON2 is not None:
        return _ARGON2.hash(password)
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Constant-time verification of a password against Argon2id or scrypt hash."""
    if not password or not stored_hash:
        return False
    if stored_hash.startswith("$argon2") and _ARGON2 is not None:
        try:
            return bool(_ARGON2.verify(stored_hash, password))
        except Exception:
            return False
    if stored_hash.startswith("scrypt$"):
        parts = stored_hash.split("$")
        if len(parts) != 3:
            return False
        salt = bytes.fromhex(parts[1])
        expected = bytes.fromhex(parts[2])
        dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(dk, expected)
    return False


def _hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def is_secure_cookie_env(request: Request | None = None) -> bool:
    if os.environ.get("ROUTEIQ_ENV", "").lower() == "production":
        return True
    if request is not None:
        if request.url.scheme == "https":
            return True
        if request.headers.get("x-forwarded-proto", "").lower() == "https":
            return True
    return False


def set_session_cookies(
    response: Response,
    *,
    raw_token: str,
    csrf_token: str,
    max_age_seconds: int,
    request: Request | None = None,
) -> None:
    secure = is_secure_cookie_env(request)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        max_age=max_age_seconds,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        max_age=max_age_seconds,
        httponly=False,
        samesite="lax",
        secure=secure,
        path="/",
    )


def clear_session_cookies(response: Response, request: Request | None = None) -> None:
    secure = is_secure_cookie_env(request)
    response.delete_cookie(SESSION_COOKIE_NAME, path="/", samesite="lax", secure=secure)
    response.delete_cookie(CSRF_COOKIE_NAME, path="/", samesite="lax", secure=secure)


def record_audit_log(
    conn: sqlite3.Connection,
    *,
    actor_user_id: int | None,
    actor_role: str,
    action: str,
    resource_type: str,
    resource_id: str = "",
    correlation_id: str = "",
    details: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO audit_logs (
            actor_user_id, actor_role, action, resource_type,
            resource_id, correlation_id, details_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            actor_user_id,
            actor_role,
            action,
            resource_type,
            str(resource_id),
            correlation_id,
            json.dumps(details or {}, ensure_ascii=False),
            _now_iso(),
        ),
    )


def get_user_roles(conn: sqlite3.Connection, user_id: int) -> list[str]:
    rows = conn.execute(
        """
        SELECT r.name FROM roles r
        JOIN user_roles ur ON ur.role_id = r.id
        WHERE ur.user_id = ?
        ORDER BY r.name
        """,
        (user_id,),
    ).fetchall()
    return [str(r["name"]) for r in rows]


def get_owner_properties(conn: sqlite3.Connection, user_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT ho.hotel_code, ho.approval_status, ho.is_synthetic,
               h.hotel_name, h.city_name, h.state, h.star_rating, h.data_source
        FROM hotel_owners ho
        JOIN hotels h ON h.hotel_code = ho.hotel_code
        WHERE ho.user_id = ? AND ho.approval_status = 'approved'
        ORDER BY h.hotel_name
        """,
        (user_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def create_session(
    conn: sqlite3.Connection,
    user_id: int,
    *,
    ttl_seconds: int = DEFAULT_SESSION_TTL_HOURS * 3600,
    user_agent: str = "",
    ip_address: str = "",
) -> dict[str, Any]:
    raw_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(24)
    token_hash = _hash_session_token(raw_token)
    now = _now()
    expires = now + timedelta(seconds=ttl_seconds)
    conn.execute(
        """
        INSERT INTO sessions (session_hash, user_id, csrf_token, expires_at, revoked_at, user_agent, ip_address, created_at)
        VALUES (?, ?, ?, ?, NULL, ?, ?, ?)
        """,
        (token_hash, user_id, csrf_token, expires.isoformat(), user_agent[:200], ip_address[:64], now.isoformat()),
    )
    return {
        "raw_token": raw_token,
        "csrf_token": csrf_token,
        "expires_at": expires.isoformat(),
        "max_age_seconds": ttl_seconds,
    }


def resolve_session_user(
    db_path: str | Path,
    raw_token: str | None,
) -> dict[str, Any] | None:
    """Resolve an active, non-expired, non-revoked session cookie to a user dict."""
    if not raw_token:
        return None
    token_hash = _hash_session_token(raw_token)
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT s.session_hash, s.csrf_token, s.expires_at, s.revoked_at,
                   u.id AS user_id, u.email, u.full_name, u.account_status, u.phone, u.is_synthetic
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.session_hash = ?
            """,
            (token_hash,),
        ).fetchone()
        if row is None:
            return None
        if row["revoked_at"] is not None:
            return None
        expires_at = datetime.fromisoformat(str(row["expires_at"]))
        if expires_at <= _now():
            return None
        if row["account_status"] != "active":
            return None

        user_id = int(row["user_id"])
        roles = get_user_roles(conn, user_id)
        owner_props = get_owner_properties(conn, user_id) if "hotel_owner" in roles else []
        return {
            "user_id": user_id,
            "email": row["email"],
            "full_name": row["full_name"],
            "account_status": row["account_status"],
            "phone": row["phone"],
            "is_synthetic": bool(row["is_synthetic"]),
            "roles": roles,
            "primary_role": roles[0] if roles else "guest",
            "csrf_token": row["csrf_token"],
            "session_hash": row["session_hash"],
            "expires_at": row["expires_at"],
            "owned_properties": owner_props,
            "owned_hotel_codes": [p["hotel_code"] for p in owner_props],
        }
    finally:
        conn.close()


def revoke_session(db_path: str | Path, raw_token: str | None) -> bool:
    if not raw_token:
        return False
    token_hash = _hash_session_token(raw_token)
    conn = get_connection(db_path)
    try:
        cur = conn.execute(
            "UPDATE sessions SET revoked_at = ? WHERE session_hash = ? AND revoked_at IS NULL",
            (_now_iso(), token_hash),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def verify_csrf(session_user: dict[str, Any], csrf_header: str | None) -> None:
    expected = session_user.get("csrf_token", "")
    if not csrf_header or not expected or not hmac.compare_digest(csrf_header, expected):
        raise HTTPException(status_code=403, detail="Invalid or missing CSRF token.")


def assert_owner_property_access(
    conn: sqlite3.Connection,
    *,
    user: dict[str, Any],
    hotel_code: str,
) -> None:
    """Enforce strict property-level isolation: owners can only access explicitly approved properties."""
    roles = set(user.get("roles", []))
    if "admin" in roles:
        return
    if "hotel_owner" not in roles:
        raise HTTPException(status_code=403, detail="Hotel owner role required.")
    row = conn.execute(
        """
        SELECT 1 FROM hotel_owners
        WHERE user_id = ? AND hotel_code = ? AND approval_status = 'approved'
        """,
        (int(user["user_id"]), hotel_code),
    ).fetchone()
    if row is None:
        raise HTTPException(
            status_code=403,
            detail=f"You are not authorized to access property '{hotel_code}'.",
        )
