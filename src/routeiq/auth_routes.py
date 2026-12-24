"""Authentication & account management API routes (Phase 3.3B).

Endpoints:
- POST /api/auth/register (guest active immediately; travel_agent/hotel_owner pending admin approval; admin/exec blocked)
- POST /api/auth/login (Argon2 verification, HttpOnly session cookie, CSRF cookie)
- POST /api/auth/logout (revokes session in SQLite, clears cookies, CSRF checked)
- GET  /api/auth/me (current session profile, roles, expiry, owned properties)
- PATCH /api/auth/profile (update own name/phone, CSRF checked)
- GET  /api/auth/notifications & POST /api/auth/notifications/{id}/read
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Any, Callable, Literal

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from routeiq.auth import verify_role_key
from routeiq.db import DEFAULT_DB_PATH, get_connection
from routeiq.migrations import run_migrations
from routeiq.pms_service import sanitize_ugc
from routeiq.session_auth import (
    DEFAULT_SESSION_TTL_HOURS,
    PUBLIC_REGISTER_ROLES,
    SESSION_COOKIE_NAME,
    clear_session_cookies,
    create_session,
    get_owner_properties,
    get_user_roles,
    hash_password,
    record_audit_log,
    resolve_session_user,
    revoke_session,
    set_session_cookies,
    verify_csrf,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["authentication"])


def get_active_db_path(request: Request) -> Path:
    if hasattr(request.app.state, "db_path"):
        return Path(request.app.state.db_path)
    env_p = os.environ.get("ROUTEIQ_DB_PATH", "").strip()
    if env_p:
        return Path(env_p)
    return Path(__file__).resolve().parents[2] / DEFAULT_DB_PATH


def ensure_pms_db(request: Request) -> Path:
    db_path = get_active_db_path(request)
    if getattr(request.app.state, "_pms_migrated_path", None) != str(db_path):
        use_kaggle = getattr(
            request.app.state,
            "include_kaggle_curated",
            db_path.resolve() == (Path(__file__).resolve().parents[2] / DEFAULT_DB_PATH).resolve(),
        )
        run_migrations(
            db_path,
            seed_demo_accounts=True,
            include_india_extended=True,
            include_kaggle_curated=bool(use_kaggle),
        )
        request.app.state._pms_migrated_path = str(db_path)
    return db_path


def get_optional_session_user(
    request: Request,
    riq_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
) -> dict[str, Any] | None:
    db_path = ensure_pms_db(request)
    return resolve_session_user(db_path, riq_session)


def require_session_user(
    request: Request,
    riq_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
    x_csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    user = resolve_session_user(db_path, riq_session)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    if request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
        verify_csrf(user, x_csrf_token)
    return user


def require_app_roles(allowed_roles: set[str], *, allow_api_key: bool = False) -> Callable[..., dict[str, Any]]:
    """Enforce backend role authorization via HttpOnly session (+ CSRF on writes) or optional admin X-API-Key."""

    def _dep(
        request: Request,
        riq_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
        x_csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    ) -> dict[str, Any]:
        db_path = ensure_pms_db(request)
        if allow_api_key and x_api_key:
            key_role = verify_role_key(x_api_key)
            if key_role is None:
                raise HTTPException(status_code=401, detail="Invalid API key.")
            mapped = "travel_agent" if key_role == "b2c" else key_role
            if mapped not in allowed_roles and key_role not in allowed_roles:
                raise HTTPException(status_code=403, detail="Insufficient API key permissions.")
            return {
                "user_id": None,
                "email": f"apikey:{key_role}",
                "full_name": f"API Key ({key_role})",
                "account_status": "active",
                "roles": [mapped],
                "primary_role": mapped,
                "owned_properties": [],
                "owned_hotel_codes": [],
                "via_api_key": True,
            }

        user = resolve_session_user(db_path, riq_session)
        if user is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        if request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
            verify_csrf(user, x_csrf_token)
        if not (set(user.get("roles", [])) & allowed_roles):
            raise HTTPException(
                status_code=403,
                detail=f"Role not authorized. Required one of: {sorted(allowed_roles)}",
            )
        return user

    return _dep


class RegisterRequest(BaseModel):
    email: str = Field(min_length=5, max_length=160)
    full_name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=8, max_length=128)
    phone: str = Field(default="", max_length=32)
    role: str = Field(default="guest")


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=160)
    password: str = Field(min_length=1, max_length=128)
    remember_me: bool = False
    ttl_seconds: int | None = Field(default=None, ge=1, le=86400 * 30)


class ProfileUpdateRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    phone: str | None = Field(default=None, max_length=32)


@router.post("/register", status_code=201)
def register_account(payload: RegisterRequest, request: Request) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    role = payload.role.strip().lower()
    if role in {"admin", "executive"}:
        raise HTTPException(
            status_code=403,
            detail="Administrator and executive accounts must be provisioned by an authorized administrator.",
        )
    if role not in PUBLIC_REGISTER_ROLES:
        raise HTTPException(status_code=422, detail=f"Unsupported registration role '{role}'.")

    email = payload.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(status_code=422, detail="Please enter a valid email address.")

    account_status = "active" if role == "guest" else "pending_approval"
    now = datetime.now(timezone.utc).isoformat()
    pw_hash = hash_password(payload.password)

    conn = get_connection(db_path)
    try:
        exists = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if exists is not None:
            raise HTTPException(status_code=409, detail="An account with this email already exists.")

        cur = conn.execute(
            """
            INSERT INTO users (email, full_name, password_hash, account_status, phone, is_synthetic, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                email,
                sanitize_ugc(payload.full_name, 120),
                pw_hash,
                account_status,
                sanitize_ugc(payload.phone, 32),
                now,
                now,
            ),
        )
        user_id = int(cur.lastrowid)
        role_row = conn.execute("SELECT id FROM roles WHERE name = ?", (role,)).fetchone()
        if role_row is None:
            raise HTTPException(status_code=500, detail="Role catalog not initialized.")
        conn.execute(
            "INSERT INTO user_roles (user_id, role_id, assigned_at) VALUES (?, ?, ?)",
            (user_id, int(role_row["id"]), now),
        )

        welcome_msg = (
            "Your guest account is active. You can explore hotels, save favorites, and book stays."
            if account_status == "active"
            else f"Your {role.replace('_', ' ')} application is pending administrator approval."
        )
        conn.execute(
            "INSERT INTO notifications (user_id, category, title, message, is_read, created_at) VALUES (?, 'account', 'Account Registered', ?, 0, ?)",
            (user_id, welcome_msg, now),
        )
        record_audit_log(
            conn,
            actor_user_id=user_id,
            actor_role=role,
            action="USER_REGISTERED",
            resource_type="user",
            resource_id=str(user_id),
            details={"email": email, "role": role, "account_status": account_status},
        )
        conn.commit()
        return {
            "status": "registered",
            "user": {
                "user_id": user_id,
                "email": email,
                "full_name": sanitize_ugc(payload.full_name, 120),
                "roles": [role],
                "account_status": account_status,
            },
            "requires_approval": account_status != "active",
            "message": welcome_msg,
        }
    finally:
        conn.close()


@router.post("/login")
def login_account(payload: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    email = payload.email.strip().lower()
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if row is None or not verify_password(payload.password, str(row["password_hash"])):
            raise HTTPException(status_code=401, detail="Invalid email or password.")

        status = str(row["account_status"])
        if status == "pending_approval":
            raise HTTPException(
                status_code=403,
                detail="Your account is pending administrator approval before sign-in.",
            )
        if status == "suspended":
            raise HTTPException(status_code=403, detail="Your account has been suspended by an administrator.")
        if status == "rejected":
            raise HTTPException(status_code=403, detail="Your account application was not approved.")

        user_id = int(row["id"])
        roles = get_user_roles(conn, user_id)
        ttl = (
            payload.ttl_seconds
            if payload.ttl_seconds is not None
            else (14 * 86400 if payload.remember_me else DEFAULT_SESSION_TTL_HOURS * 3600)
        )
        sess = create_session(
            conn,
            user_id,
            ttl_seconds=ttl,
            user_agent=request.headers.get("user-agent", ""),
            ip_address=request.client.host if request.client else "",
        )
        owner_props = get_owner_properties(conn, user_id) if "hotel_owner" in roles else []
        record_audit_log(
            conn,
            actor_user_id=user_id,
            actor_role=roles[0] if roles else "guest",
            action="USER_LOGIN",
            resource_type="session",
            resource_id=str(user_id),
            details={"email": email},
        )
        conn.commit()

        set_session_cookies(
            response,
            raw_token=sess["raw_token"],
            csrf_token=sess["csrf_token"],
            max_age_seconds=sess["max_age_seconds"],
            request=request,
        )
        return {
            "authenticated": True,
            "csrf_token": sess["csrf_token"],
            "expires_at": sess["expires_at"],
            "user": {
                "user_id": user_id,
                "email": row["email"],
                "full_name": row["full_name"],
                "phone": row["phone"],
                "account_status": status,
                "is_synthetic": bool(row["is_synthetic"]),
                "roles": roles,
                "primary_role": roles[0] if roles else "guest",
                "owned_properties": owner_props,
            },
        }
    finally:
        conn.close()


@router.post("/logout")
def logout_account(
    request: Request,
    response: Response,
    riq_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
    x_csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    user = resolve_session_user(db_path, riq_session)
    if user is not None:
        verify_csrf(user, x_csrf_token)
        revoke_session(db_path, riq_session)
        conn = get_connection(db_path)
        try:
            record_audit_log(
                conn,
                actor_user_id=user["user_id"],
                actor_role=user["primary_role"],
                action="USER_LOGOUT",
                resource_type="session",
                resource_id=str(user["user_id"]),
            )
            conn.commit()
        finally:
            conn.close()
    clear_session_cookies(response, request)
    return {"authenticated": False, "status": "logged_out"}


@router.get("/me")
def get_me(user: dict[str, Any] | None = Depends(get_optional_session_user)) -> dict[str, Any]:
    if user is None:
        return {"authenticated": False, "user": None}
    safe = {k: v for k, v in user.items() if k != "session_hash"}
    return {
        "authenticated": True,
        "csrf_token": user["csrf_token"],
        "expires_at": user["expires_at"],
        "user": safe,
    }


@router.patch("/profile")
def update_profile(
    payload: ProfileUpdateRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        full_name = sanitize_ugc(payload.full_name, 120) if payload.full_name is not None else user["full_name"]
        phone = sanitize_ugc(payload.phone, 32) if payload.phone is not None else user["phone"]
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "UPDATE users SET full_name = ?, phone = ?, updated_at = ? WHERE id = ?",
            (full_name, phone, now, int(user["user_id"])),
        )
        conn.commit()
        return {"status": "updated", "full_name": full_name, "phone": phone}
    finally:
        conn.close()


@router.get("/notifications")
def list_notifications(
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM notifications WHERE user_id = ? ORDER BY created_at DESC LIMIT 50",
            (int(user["user_id"]),),
        ).fetchall()
        items = [dict(r) for r in rows]
        unread = sum(1 for i in items if not int(i["is_read"]))
        return {"count": len(items), "unread_count": unread, "notifications": items}
    finally:
        conn.close()


@router.post("/notifications/{notification_id}/read")
def mark_notification_read(
    notification_id: int,
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        conn.execute(
            "UPDATE notifications SET is_read = 1 WHERE id = ? AND user_id = ?",
            (notification_id, int(user["user_id"])),
        )
        conn.commit()
        return {"status": "ok", "notification_id": notification_id}
    finally:
        conn.close()
