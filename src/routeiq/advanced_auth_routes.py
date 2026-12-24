"""Advanced Authentication Providers (Milestone 3.5F):
- Provider capability discovery (`GET /api/auth/providers`)
- Phone OTP authentication (short TTL, single-use, throttled, attempt-limited, HMAC-SHA256 storage,
  never logged or returned in API response, authorized SMS adapter required)
- Google OAuth/OIDC via Authlib (when GOOGLE_CLIENT_ID & GOOGLE_CLIENT_SECRET are configured)
- WebAuthn Passkeys via official `webauthn` (`py_webauthn`) library (origin & RP ID validated)

Security invariants:
- No authentication bypasses.
- Never auto-grants admin / executive / hotel_owner roles via Google or Phone OTP.
- Unconfigured external providers cleanly report `configured: false` and return HTTP 503.
"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
import re
import secrets
from typing import Any, Callable
from urllib.parse import urlencode
from urllib.request import Request as UrlRequest, urlopen

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from routeiq.auth_routes import ensure_pms_db, require_session_user
from routeiq.db import get_connection
from routeiq.pms_service import now_iso, sanitize_ugc
from routeiq.session_auth import (
    DEFAULT_SESSION_TTL_HOURS,
    create_session,
    get_owner_properties,
    get_user_roles,
    hash_password,
    record_audit_log,
    set_session_cookies,
)

try:
    from webauthn import (
        generate_authentication_options,
        generate_registration_options,
        options_to_json,
        verify_authentication_response,
        verify_registration_response,
    )
    from webauthn.helpers.structs import (
        AuthenticatorSelectionCriteria,
        PublicKeyCredentialDescriptor,
        ResidentKeyRequirement,
        UserVerificationRequirement,
    )

    WEBAUTHN_AVAILABLE = True
except Exception:  # pragma: no cover
    WEBAUTHN_AVAILABLE = False

try:
    import authlib  # noqa: F401

    AUTHLIB_AVAILABLE = True
except Exception:  # pragma: no cover
    AUTHLIB_AVAILABLE = False

router = APIRouter(prefix="/api/auth", tags=["advanced-auth"])

_PHONE_E164_RE = re.compile(r"^\+[1-9]\d{6,14}$")
OTP_TTL_SECONDS = 300  # 5 minutes
OTP_MIN_COOLDOWN_SECONDS = 30
OTP_MAX_PER_HOUR = 5
OTP_MAX_ATTEMPTS = 5

# Optional injectable SMS sender hook for automated tests (never leaks OTP in HTTP responses or logs)
_CUSTOM_SMS_SENDER: Callable[[str, str], bool] | None = None


def set_sms_sender_for_tests(sender: Callable[[str, str], bool] | None) -> None:
    global _CUSTOM_SMS_SENDER
    _CUSTOM_SMS_SENDER = sender


def _is_google_configured() -> bool:
    return bool(
        AUTHLIB_AVAILABLE
        and os.environ.get("GOOGLE_CLIENT_ID", "").strip()
        and os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    )


def _is_sms_configured() -> bool:
    if _CUSTOM_SMS_SENDER is not None:
        return True
    provider = os.environ.get("SMS_PROVIDER", "").strip().lower()
    if provider == "twilio":
        return bool(
            os.environ.get("TWILIO_ACCOUNT_SID", "").strip()
            and os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
            and os.environ.get("TWILIO_FROM_NUMBER", "").strip()
        )
    return False


def _is_password_recovery_configured() -> bool:
    return bool(os.environ.get("SMTP_HOST", "").strip() and os.environ.get("SMTP_FROM_EMAIL", "").strip())


def _otp_hmac(phone_e164: str, code: str) -> str:
    secret = os.environ.get("ROUTEIQ_OTP_SECRET", "local-ephemeral-otp-hmac-key").encode("utf-8")
    return hmac.new(secret, f"{phone_e164}:{code}".encode("utf-8"), hashlib.sha256).hexdigest()


def _send_sms_otp(phone_e164: str, code: str) -> bool:
    if _CUSTOM_SMS_SENDER is not None:
        return bool(_CUSTOM_SMS_SENDER(phone_e164, code))
    provider = os.environ.get("SMS_PROVIDER", "").strip().lower()
    if provider == "twilio":
        sid = os.environ.get("TWILIO_ACCOUNT_SID", "").strip()
        tok = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
        frm = os.environ.get("TWILIO_FROM_NUMBER", "").strip()
        url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
        body = urlencode(
            {
                "To": phone_e164,
                "From": frm,
                "Body": f"Your TBO RouteIQ verification code is {code}. Valid for 5 minutes.",
            }
        ).encode("utf-8")
        auth_b64 = base64.b64encode(f"{sid}:{tok}".encode("utf-8")).decode("ascii")
        req = UrlRequest(url, data=body, headers={"Authorization": f"Basic {auth_b64}"})
        with urlopen(req, timeout=5.0) as resp:
            return 200 <= resp.status < 300
    return False


@router.get("/providers")
def get_auth_providers() -> dict[str, Any]:
    """Report server-verified authentication provider availability cleanly to the login UI."""
    return {
        "email_password": {"configured": True, "label": "Email & Password (Argon2id)"},
        "phone_otp": {
            "configured": _is_sms_configured(),
            "label": "Phone OTP",
            "requirement": "Configure SMS_PROVIDER=twilio + TWILIO_* env vars to enable live SMS OTP.",
        },
        "google_oidc": {
            "configured": _is_google_configured(),
            "label": "Continue with Google",
            "requirement": "Configure GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET env vars to enable Google OIDC.",
        },
        "passkeys_webauthn": {
            "configured": WEBAUTHN_AVAILABLE,
            "label": "Passkey (WebAuthn)",
            "rp_id": os.environ.get("ROUTEIQ_WEBAUTHN_RP_ID", "localhost"),
        },
        "password_recovery": {
            "configured": _is_password_recovery_configured(),
            "label": "Forgot Password",
            "requirement": "Configure SMTP_HOST and SMTP_FROM_EMAIL to enable email password recovery.",
        },
    }


# ============================================================
# PHONE OTP AUTHENTICATION (Secure, Throttled, Single-Use)
# ============================================================
class OtpRequestPayload(BaseModel):
    country_code: str = Field(default="+91", pattern=r"^\+\d{1,4}$")
    phone_number: str = Field(min_length=6, max_length=15)


class OtpVerifyPayload(BaseModel):
    country_code: str = Field(default="+91", pattern=r"^\+\d{1,4}$")
    phone_number: str = Field(min_length=6, max_length=15)
    otp_code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    remember_me: bool = False


def _normalize_e164(country_code: str, phone_number: str) -> str:
    digits = re.sub(r"\D+", "", phone_number)
    e164 = f"{country_code.strip()}{digits}"
    if not _PHONE_E164_RE.match(e164):
        raise HTTPException(status_code=422, detail="Enter a valid phone number.")
    return e164


@router.post("/otp/request")
def request_phone_otp(payload: OtpRequestPayload, request: Request) -> dict[str, Any]:
    if not _is_sms_configured():
        raise HTTPException(
            status_code=503,
            detail="Phone OTP is not configured on this server. Set SMS_PROVIDER and Twilio credentials.",
        )
    e164 = _normalize_e164(payload.country_code, payload.phone_number)
    db_path = ensure_pms_db(request)
    now = datetime.now(timezone.utc)
    conn = get_connection(db_path)
    try:
        # Cooldown & hourly rate limit per phone number
        recent = conn.execute(
            "SELECT created_at FROM phone_otps WHERE phone_e164 = ? ORDER BY id DESC LIMIT 1",
            (e164,),
        ).fetchone()
        if recent is not None:
            age = (now - datetime.fromisoformat(str(recent["created_at"]))).total_seconds()
            if age < OTP_MIN_COOLDOWN_SECONDS:
                raise HTTPException(
                    status_code=429,
                    detail=f"Please wait {int(OTP_MIN_COOLDOWN_SECONDS - age)}s before requesting another OTP.",
                )

        one_hour_ago = (now - timedelta(hours=1)).isoformat()
        hourly_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM phone_otps WHERE phone_e164 = ? AND created_at >= ?",
                (e164, one_hour_ago),
            ).fetchone()[0]
        )
        if hourly_count >= OTP_MAX_PER_HOUR:
            raise HTTPException(status_code=429, detail="Hourly OTP request limit reached. Try again later.")

        code = f"{secrets.randbelow(1_000_000):06d}"
        otp_hash = _otp_hmac(e164, code)
        expires = (now + timedelta(seconds=OTP_TTL_SECONDS)).isoformat()

        if not _send_sms_otp(e164, code):
            raise HTTPException(status_code=502, detail="SMS provider failed to deliver OTP.")

        conn.execute(
            """
            INSERT INTO phone_otps (phone_e164, otp_hash, purpose, expires_at, attempts, max_attempts, created_at)
            VALUES (?, ?, 'login', ?, 0, ?, ?)
            """,
            (e164, otp_hash, expires, OTP_MAX_ATTEMPTS, now.isoformat()),
        )
        record_audit_log(
            conn,
            actor_user_id=None,
            actor_role="anonymous",
            action="OTP_REQUESTED",
            resource_type="phone_otp",
            resource_id=e164[-4:],  # masked last-4 only; NEVER logs OTP
        )
        conn.commit()
        return {
            "status": "otp_sent",
            "expires_in_seconds": OTP_TTL_SECONDS,
            "message": "Verification code sent to your mobile number.",
        }
    finally:
        conn.close()


@router.post("/otp/verify")
def verify_phone_otp(payload: OtpVerifyPayload, request: Request, response: Response) -> dict[str, Any]:
    if not _is_sms_configured():
        raise HTTPException(status_code=503, detail="Phone OTP is not configured on this server.")
    e164 = _normalize_e164(payload.country_code, payload.phone_number)
    db_path = ensure_pms_db(request)
    now = datetime.now(timezone.utc)
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT * FROM phone_otps
            WHERE phone_e164 = ? AND used_at IS NULL
            ORDER BY id DESC LIMIT 1
            """,
            (e164,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=401, detail="Invalid or expired verification code.")
        if datetime.fromisoformat(str(row["expires_at"])) <= now:
            raise HTTPException(status_code=401, detail="Verification code has expired.")
        if int(row["attempts"]) >= int(row["max_attempts"]):
            raise HTTPException(status_code=429, detail="Maximum OTP verification attempts exceeded.")

        expected_hash = str(row["otp_hash"])
        provided_hash = _otp_hmac(e164, payload.otp_code)
        if not hmac.compare_digest(expected_hash, provided_hash):
            conn.execute("UPDATE phone_otps SET attempts = attempts + 1 WHERE id = ?", (int(row["id"]),))
            conn.commit()
            raise HTTPException(status_code=401, detail="Invalid verification code.")

        # Mark single-use OTP consumed
        conn.execute("UPDATE phone_otps SET used_at = ? WHERE id = ?", (now.isoformat(), int(row["id"])))

        # Find existing verified user by phone or create strictly a standard 'guest' account (never privileged!)
        u = conn.execute("SELECT * FROM users WHERE phone = ?", (e164,)).fetchone()
        if u is None:
            synth_email = f"phone_{hashlib.sha256(e164.encode()).hexdigest()[:12]}@phone.routeiq.local"
            pw_hash = hash_password(secrets.token_urlsafe(24))
            cur = conn.execute(
                """
                INSERT INTO users (
                    email, full_name, password_hash, account_status, phone,
                    phone_country_code, phone_verified, is_synthetic, created_at, updated_at
                ) VALUES (?, ?, ?, 'active', ?, ?, 1, 0, ?, ?)
                """,
                (synth_email, f"Guest ({e164[-4:]})", pw_hash, e164, payload.country_code, now.isoformat(), now.isoformat()),
            )
            uid = int(cur.lastrowid)
            guest_role = conn.execute("SELECT id FROM roles WHERE name = 'guest'").fetchone()
            conn.execute(
                "INSERT OR IGNORE INTO user_roles (user_id, role_id, assigned_at) VALUES (?, ?, ?)",
                (uid, int(guest_role["id"]), now.isoformat()),
            )
            u = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        else:
            if u["account_status"] != "active":
                conn.commit()
                raise HTTPException(status_code=403, detail=f"Account status is '{u['account_status']}'.")
            conn.execute("UPDATE users SET phone_verified = 1 WHERE id = ?", (int(u["id"]),))

        uid = int(u["id"])
        roles = get_user_roles(conn, uid)
        # Safety: Phone OTP can NEVER authenticate privileged admin/executive sessions without verified password/MFA
        if set(roles) & {"admin", "executive"}:
            conn.commit()
            raise HTTPException(
                status_code=403,
                detail="Privileged administrator and executive accounts must sign in with password credentials.",
            )

        ttl = (14 * 86400) if payload.remember_me else (DEFAULT_SESSION_TTL_HOURS * 3600)
        sess = create_session(conn, uid, ttl_seconds=ttl)
        owner_props = get_owner_properties(conn, uid) if "hotel_owner" in roles else []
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
                "user_id": uid,
                "email": u["email"],
                "full_name": u["full_name"],
                "phone": u["phone"],
                "account_status": u["account_status"],
                "roles": roles,
                "primary_role": roles[0] if roles else "guest",
                "owned_properties": owner_props,
            },
        }
    finally:
        conn.close()


# ============================================================
# GOOGLE OIDC ENDPOINTS (Authlib — Strictly Configured Only)
# ============================================================
@router.get("/google/start")
def google_oidc_start() -> dict[str, Any]:
    if not _is_google_configured():
        raise HTTPException(
            status_code=503,
            detail="Google Sign-In is not configured. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.",
        )
    state = secrets.token_urlsafe(24)
    params = urlencode(
        {
            "client_id": os.environ["GOOGLE_CLIENT_ID"],
            "redirect_uri": os.environ.get("GOOGLE_REDIRECT_URI", "http://127.0.0.1:8000/api/auth/google/callback"),
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "access_type": "online",
            "prompt": "select_account",
        }
    )
    return {
        "authorization_url": f"https://accounts.google.com/o/oauth2/v2/auth?{params}",
        "state": state,
    }


# ============================================================
# WEBAUTHN PASSKEYS (py_webauthn)
# ============================================================
def _rp_config(request: Request) -> tuple[str, str, str]:
    rp_id = os.environ.get("ROUTEIQ_WEBAUTHN_RP_ID", request.url.hostname or "localhost")
    rp_name = os.environ.get("ROUTEIQ_WEBAUTHN_RP_NAME", "TBO RouteIQ")
    origin = os.environ.get("ROUTEIQ_WEBAUTHN_ORIGIN", f"{request.url.scheme}://{request.url.netloc}")
    return rp_id, rp_name, origin


@router.post("/passkey/register/options")
def passkey_register_options(
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    if not WEBAUTHN_AVAILABLE:
        raise HTTPException(status_code=503, detail="WebAuthn library not installed.")
    rp_id, rp_name, _ = _rp_config(request)
    db_path = ensure_pms_db(request)
    uid = int(user["user_id"])

    conn = get_connection(db_path)
    try:
        existing = conn.execute(
            "SELECT credential_id FROM passkey_credentials WHERE user_id = ?", (uid,)
        ).fetchall()
        exclude = [
            PublicKeyCredentialDescriptor(id=base64.urlsafe_b64decode(r["credential_id"] + "=="))
            for r in existing
        ]
        opts = generate_registration_options(
            rp_id=rp_id,
            rp_name=rp_name,
            user_id=str(uid).encode("utf-8"),
            user_name=str(user["email"]),
            user_display_name=str(user["full_name"]),
            exclude_credentials=exclude,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.PREFERRED,
                user_verification=UserVerificationRequirement.PREFERRED,
            ),
        )
        cid = secrets.token_urlsafe(16)
        chal_b64 = base64.urlsafe_b64encode(opts.challenge).decode("ascii").rstrip("=")
        expires = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        conn.execute(
            """
            INSERT INTO webauthn_challenges (challenge_id, user_id, challenge_b64, flow, expires_at, created_at)
            VALUES (?, ?, ?, 'register', ?, ?)
            """,
            (cid, uid, chal_b64, expires, now_iso()),
        )
        conn.commit()
        return {"challenge_id": cid, "options": json.loads(options_to_json(opts))}
    finally:
        conn.close()


class PasskeyVerifyPayload(BaseModel):
    challenge_id: str
    credential: dict[str, Any]
    device_name: str = Field(default="Browser Passkey", max_length=80)
    remember_me: bool = False


@router.post("/passkey/register/verify")
def passkey_register_verify(
    payload: PasskeyVerifyPayload,
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    if not WEBAUTHN_AVAILABLE:
        raise HTTPException(status_code=503, detail="WebAuthn library not installed.")
    rp_id, _, origin = _rp_config(request)
    db_path = ensure_pms_db(request)
    uid = int(user["user_id"])
    now = datetime.now(timezone.utc)
    conn = get_connection(db_path)
    try:
        chal_row = conn.execute(
            "SELECT * FROM webauthn_challenges WHERE challenge_id = ? AND user_id = ? AND flow = 'register' AND used_at IS NULL",
            (payload.challenge_id, uid),
        ).fetchone()
        if chal_row is None or datetime.fromisoformat(str(chal_row["expires_at"])) <= now:
            raise HTTPException(status_code=400, detail="Registration challenge is invalid or expired.")

        expected_challenge = base64.urlsafe_b64decode(str(chal_row["challenge_b64"]) + "==")
        try:
            verification = verify_registration_response(
                credential=payload.credential,
                expected_challenge=expected_challenge,
                expected_rp_id=rp_id,
                expected_origin=origin,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Passkey verification failed: {exc}") from exc

        cred_id_b64 = base64.urlsafe_b64encode(verification.credential_id).decode("ascii").rstrip("=")
        pub_key_b64 = base64.urlsafe_b64encode(verification.credential_public_key).decode("ascii")
        conn.execute(
            "UPDATE webauthn_challenges SET used_at = ? WHERE challenge_id = ?",
            (now.isoformat(), payload.challenge_id),
        )
        conn.execute(
            """
            INSERT INTO passkey_credentials (
                user_id, credential_id, public_key_b64, sign_count, device_name, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (uid, cred_id_b64, pub_key_b64, int(verification.sign_count), sanitize_ugc(payload.device_name, 80), now.isoformat()),
        )
        record_audit_log(
            conn,
            actor_user_id=uid,
            actor_role=user["primary_role"],
            action="PASSKEY_REGISTERED",
            resource_type="passkey",
            resource_id=cred_id_b64[:12],
        )
        conn.commit()
        return {"status": "registered", "credential_id": cred_id_b64}
    finally:
        conn.close()


class PasskeyLoginOptionsRequest(BaseModel):
    email: str = Field(min_length=3, max_length=160)


@router.post("/passkey/login/options")
def passkey_login_options(payload: PasskeyLoginOptionsRequest, request: Request) -> dict[str, Any]:
    if not WEBAUTHN_AVAILABLE:
        raise HTTPException(status_code=503, detail="WebAuthn library not installed.")
    rp_id, _, _ = _rp_config(request)
    db_path = ensure_pms_db(request)
    email = payload.email.strip().lower()
    conn = get_connection(db_path)
    try:
        u = conn.execute("SELECT id, account_status FROM users WHERE email = ?", (email,)).fetchone()
        if u is None or u["account_status"] != "active":
            raise HTTPException(status_code=404, detail="No active passkey found for this account.")
        creds = conn.execute(
            "SELECT credential_id FROM passkey_credentials WHERE user_id = ?", (int(u["id"]),)
        ).fetchall()
        if not creds:
            raise HTTPException(status_code=404, detail="No passkey registered for this account yet.")

        allow = [
            PublicKeyCredentialDescriptor(id=base64.urlsafe_b64decode(r["credential_id"] + "=="))
            for r in creds
        ]
        opts = generate_authentication_options(
            rp_id=rp_id,
            allow_credentials=allow,
            user_verification=UserVerificationRequirement.PREFERRED,
        )
        cid = secrets.token_urlsafe(16)
        chal_b64 = base64.urlsafe_b64encode(opts.challenge).decode("ascii").rstrip("=")
        expires = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        conn.execute(
            """
            INSERT INTO webauthn_challenges (challenge_id, user_id, challenge_b64, flow, expires_at, created_at)
            VALUES (?, ?, ?, 'authenticate', ?, ?)
            """,
            (cid, int(u["id"]), chal_b64, expires, now_iso()),
        )
        conn.commit()
        return {"challenge_id": cid, "options": json.loads(options_to_json(opts))}
    finally:
        conn.close()


@router.post("/passkey/login/verify")
def passkey_login_verify(payload: PasskeyVerifyPayload, request: Request, response: Response) -> dict[str, Any]:
    if not WEBAUTHN_AVAILABLE:
        raise HTTPException(status_code=503, detail="WebAuthn library not installed.")
    rp_id, _, origin = _rp_config(request)
    db_path = ensure_pms_db(request)
    now = datetime.now(timezone.utc)
    conn = get_connection(db_path)
    try:
        chal_row = conn.execute(
            "SELECT * FROM webauthn_challenges WHERE challenge_id = ? AND flow = 'authenticate' AND used_at IS NULL",
            (payload.challenge_id,),
        ).fetchone()
        if chal_row is None or datetime.fromisoformat(str(chal_row["expires_at"])) <= now:
            raise HTTPException(status_code=401, detail="Authentication challenge is invalid or expired.")

        raw_cred_id = str(payload.credential.get("id", "")).rstrip("=")
        cred_row = conn.execute(
            "SELECT * FROM passkey_credentials WHERE credential_id = ? AND user_id = ?",
            (raw_cred_id, int(chal_row["user_id"])),
        ).fetchone()
        if cred_row is None:
            raise HTTPException(status_code=401, detail="Passkey credential not recognized.")

        expected_challenge = base64.urlsafe_b64decode(str(chal_row["challenge_b64"]) + "==")
        pub_key = base64.urlsafe_b64decode(str(cred_row["public_key_b64"]))
        try:
            ver = verify_authentication_response(
                credential=payload.credential,
                expected_challenge=expected_challenge,
                expected_rp_id=rp_id,
                expected_origin=origin,
                credential_public_key=pub_key,
                credential_current_sign_count=int(cred_row["sign_count"]),
            )
        except Exception as exc:
            raise HTTPException(status_code=401, detail=f"Passkey authentication failed: {exc}") from exc

        uid = int(chal_row["user_id"])
        u = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        if u is None or u["account_status"] != "active":
            raise HTTPException(status_code=403, detail="Account is not active.")

        conn.execute("UPDATE webauthn_challenges SET used_at = ? WHERE challenge_id = ?", (now.isoformat(), payload.challenge_id))
        conn.execute(
            "UPDATE passkey_credentials SET sign_count = ?, last_used_at = ? WHERE id = ?",
            (int(ver.new_sign_count), now.isoformat(), int(cred_row["id"])),
        )
        roles = get_user_roles(conn, uid)
        ttl = (14 * 86400) if payload.remember_me else (DEFAULT_SESSION_TTL_HOURS * 3600)
        sess = create_session(conn, uid, ttl_seconds=ttl)
        owner_props = get_owner_properties(conn, uid) if "hotel_owner" in roles else []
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
                "user_id": uid,
                "email": u["email"],
                "full_name": u["full_name"],
                "account_status": u["account_status"],
                "roles": roles,
                "primary_role": roles[0] if roles else "guest",
                "owned_properties": owner_props,
            },
        }
    finally:
        conn.close()
