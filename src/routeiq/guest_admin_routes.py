"""Guest experience, verified feedback, and Admin governance API routes (Milestones 3.3D & 3.3E)."""

from __future__ import annotations

from datetime import date, timedelta
import json
from typing import Any, Literal
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from routeiq.auth_routes import (
    ensure_pms_db,
    get_optional_session_user,
    require_app_roles,
    require_session_user,
)
from routeiq.db import get_connection
from routeiq.pms_service import (
    compute_server_booking_price,
    create_inventory_booking_transactional,
    is_room_eligible_for_dates,
    now_iso,
    sanitize_ugc,
    validate_date_range,
)
from routeiq.pricing import (
    MAX_ADULTS,
    MAX_CHILDREN,
    MAX_ROOMS,
    OPTIONAL_EXTRAS_CATALOG,
    RoomOccupancySpec,
    calculate_occupancy_pricing,
    get_property_pricing_rule,
)
from routeiq.session_auth import VALID_APP_ROLES, hash_password, record_audit_log

guest_router = APIRouter(tags=["guest-portal"])
admin_router = APIRouter(prefix="/api/admin", tags=["admin-governance"])

_admin_dep = require_app_roles({"admin"}, allow_api_key=True)


# ============================================================
# GUEST HOTEL DETAIL, QUOTES, BOOKINGS, SAVED & FEEDBACK
# ============================================================
@guest_router.get("/api/hotels/{hotel_code}/detail")
def get_hotel_detail(
    hotel_code: str,
    request: Request,
    check_in: str | None = Query(default=None),
    check_out: str | None = Query(default=None),
    adults: int = Query(default=2, ge=1, le=10),
    children: int = Query(default=0, ge=0, le=8),
) -> dict[str, Any]:
    """Dedicated hotel detail view backed strictly by database records (no fabricated reviews or availability)."""
    db_path = ensure_pms_db(request)
    d_in = check_in or (date.today() + timedelta(days=7)).isoformat()
    d_out = check_out or (date.fromisoformat(d_in) + timedelta(days=2)).isoformat()
    _, _, nights = validate_date_range(d_in, d_out)

    conn = get_connection(db_path)
    try:
        h = conn.execute("SELECT * FROM hotels WHERE hotel_code = ?", (hotel_code,)).fetchone()
        if h is None:
            raise HTTPException(status_code=404, detail=f"Hotel '{hotel_code}' not found.")

        hotel_dict = dict(h)
        hotel_dict["facilities"] = json.loads(hotel_dict["facilities_json"])

        rooms = conn.execute(
            "SELECT * FROM rooms WHERE hotel_code = ? AND is_active = 1 ORDER BY base_price_minor ASC, room_number ASC",
            (hotel_code,),
        ).fetchall()
        room_list: list[dict[str, Any]] = []
        for r in rooms:
            ok, reason = is_room_eligible_for_dates(
                conn,
                room=r,
                check_in=d_in,
                check_out=d_out,
                adults=adults,
                children=children,
                require_clean_ready=True,
            )
            pricing_ro = compute_server_booking_price(
                conn,
                hotel_code=hotel_code,
                room_base_price_minor=int(r["base_price_minor"]),
                nights=nights,
                adults=adults,
                children=children,
                rooms_count=1,
                meal_plan_code="RO",
            )
            amenities = [
                dict(a)
                for a in conn.execute(
                    "SELECT amenity_key, amenity_label, available FROM room_amenities WHERE room_id = ?",
                    (int(r["id"]),),
                ).fetchall()
            ]
            room_list.append(
                {
                    **dict(r),
                    "available": ok,
                    "availability_note": reason,
                    "amenities": amenities,
                    "price_breakdown_ro": pricing_ro,
                }
            )

        meal_plans = [
            dict(m)
            for m in conn.execute(
                "SELECT * FROM meal_plans WHERE hotel_code = ? AND is_active = 1 ORDER BY plan_code",
                (hotel_code,),
            ).fetchall()
        ]
        dietary_options = [
            dict(d)
            for d in conn.execute(
                "SELECT * FROM dietary_options WHERE hotel_code = ? ORDER BY diet_type",
                (hotel_code,),
            ).fetchall()
        ]
        rate_plans = [
            dict(rp)
            for rp in conn.execute(
                "SELECT * FROM rate_plans WHERE hotel_code = ? AND is_active = 1",
                (hotel_code,),
            ).fetchall()
        ]
        reviews = [
            dict(rv)
            for rv in conn.execute(
                """
                SELECT gr.*, u.full_name AS guest_name,
                       rr.response_text, rr.created_at AS response_created_at
                FROM guest_reviews gr
                JOIN users u ON u.id = gr.user_id
                LEFT JOIN review_responses rr ON rr.review_id = gr.id
                WHERE gr.hotel_code = ? AND gr.moderation_status = 'approved'
                ORDER BY gr.created_at DESC
                """,
                (hotel_code,),
            ).fetchall()
        ]
        avg_rating = (
            round(sum(float(rv["overall_rating"]) for rv in reviews) / len(reviews), 2)
            if reviews
            else None
        )

        return {
            "hotel": hotel_dict,
            "check_in": d_in,
            "check_out": d_out,
            "nights": nights,
            "has_direct_inventory": len(room_list) > 0,
            "pricing_rule": get_property_pricing_rule(conn, hotel_code),
            "optional_extras": OPTIONAL_EXTRAS_CATALOG,
            "rooms": room_list,
            "meal_plans": meal_plans,
            "dietary_options": dietary_options,
            "rate_plans": rate_plans,
            "gallery": [
                {"url": "/static/img/hotel-exterior.svg", "caption": "Property Exterior (Representative Synthetic Imagery)"},
                {"url": "/static/img/hotel-room.svg", "caption": "Guest Room (Representative Synthetic Imagery)"},
                {"url": "/static/img/hotel-spa.svg", "caption": "Dining & Wellness (Representative Synthetic Imagery)"},
            ],
            "reviews": reviews,
            "review_summary": {"average_rating": avg_rating, "count": len(reviews)},
            "policies": [
                "Stay dates are check-in inclusive and check-out exclusive.",
                "Prices include server-calculated room tariff, selected meal charges, GST/taxes, and service fees.",
                "Any rate change detected at revalidation requires explicit confirmation before booking.",
                "All reservations use stable idempotency keys to prevent duplicate bookings.",
            ],
        }
    finally:
        conn.close()


class GuestQuoteRequest(BaseModel):
    hotel_code: str
    room_id: int
    check_in: str
    check_out: str
    adults: int = Field(default=2, ge=1, le=MAX_ADULTS)
    children: int = Field(default=0, ge=0, le=MAX_CHILDREN)
    children_ages: list[int] | None = None
    rooms_count: int = Field(default=1, ge=1, le=MAX_ROOMS)
    room_guests: list[RoomOccupancySpec] | None = None
    meal_plan_code: Literal["RO", "BB", "HB", "FB", "AI"] = "RO"
    extra_beds: int = Field(default=0, ge=0, le=10)
    selected_extras: list[str] = Field(default_factory=list)
    supplier_quote_includes_occupancy: bool = False
    supplier_quote_includes_meal: bool = False


class GuestBookingCreateRequest(BaseModel):
    idempotency_key: str = Field(min_length=4, max_length=120)
    hotel_code: str
    room_id: int | None = None
    category: str | None = None
    requires_ac: bool | None = None
    guest_name: str = Field(min_length=2, max_length=120)
    guest_email: str = Field(default="", max_length=160)
    check_in: str
    check_out: str
    adults: int = Field(default=2, ge=1, le=MAX_ADULTS)
    children: int = Field(default=0, ge=0, le=MAX_CHILDREN)
    children_ages: list[int] | None = None
    rooms_count: int = Field(default=1, ge=1, le=MAX_ROOMS)
    room_guests: list[RoomOccupancySpec] | None = None
    meal_plan_code: Literal["RO", "BB", "HB", "FB", "AI"] = "RO"
    dietary_preference: Literal["none", "vegetarian", "non_vegetarian", "vegan", "jain", "other"] = "none"
    extra_beds: int = Field(default=0, ge=0, le=10)
    selected_extras: list[str] = Field(default_factory=list)
    expected_total_minor: int | None = None
    price_change_consent: bool = False
    correlation_id: str | None = None


@guest_router.post("/api/pricing/calculate")
@guest_router.post("/api/guest/bookings/quote")
def quote_guest_booking(payload: GuestQuoteRequest, request: Request) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    ages = list(payload.children_ages) if payload.children_ages is not None else ([8] * max(0, payload.children))
    conn = get_connection(db_path)
    try:
        room = conn.execute(
            "SELECT * FROM rooms WHERE id = ? AND hotel_code = ?",
            (payload.room_id, payload.hotel_code),
        ).fetchone()
        if room is None:
            raise HTTPException(status_code=404, detail="Room not found.")
        pricing = calculate_occupancy_pricing(
            conn,
            hotel_code=payload.hotel_code,
            base_nightly_minor=int(room["base_price_minor"]),
            check_in=payload.check_in,
            check_out=payload.check_out,
            adults=payload.adults,
            children_ages=ages,
            rooms_count=payload.rooms_count,
            room_guests=payload.room_guests,
            category=str(room["category"]),
            meal_plan_code=payload.meal_plan_code,
            extra_beds=payload.extra_beds,
            selected_extras=payload.selected_extras,
            supplier_quote_includes_occupancy=payload.supplier_quote_includes_occupancy,
            supplier_quote_includes_meal=payload.supplier_quote_includes_meal,
            validate_capacity=True,
        )
        return {
            "hotel_code": payload.hotel_code,
            "room_id": payload.room_id,
            "nights": pricing["nights"],
            "pricing": pricing,
        }
    finally:
        conn.close()


@guest_router.post("/api/guest/bookings")
def create_guest_booking(
    payload: GuestBookingCreateRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        return create_inventory_booking_transactional(
            conn,
            idempotency_key=payload.idempotency_key,
            hotel_code=payload.hotel_code,
            user_id=int(user["user_id"]),
            guest_name=payload.guest_name or user["full_name"],
            guest_email=payload.guest_email or user["email"],
            check_in=payload.check_in,
            check_out=payload.check_out,
            adults=payload.adults,
            children=payload.children,
            children_ages=payload.children_ages,
            rooms_count=payload.rooms_count,
            room_guests=payload.room_guests,
            category=payload.category,
            requires_ac=payload.requires_ac,
            specific_room_id=payload.room_id,
            meal_plan_code=payload.meal_plan_code,
            dietary_preference=payload.dietary_preference,
            extra_beds=payload.extra_beds,
            selected_extras=payload.selected_extras,
            expected_total_minor=payload.expected_total_minor,
            price_change_consent=payload.price_change_consent,
            correlation_id=payload.correlation_id,
        )
    finally:
        conn.close()


@guest_router.get("/api/guest/bookings")
def list_guest_bookings(
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT b.*, h.hotel_name, h.city_name,
                   ra.room_id, r.room_number,
                   (SELECT id FROM guest_reviews gr WHERE gr.booking_id = b.id) AS review_id
            FROM bookings b
            JOIN hotels h ON h.hotel_code = b.hotel_code
            LEFT JOIN room_allocations ra
              ON ra.booking_id = b.id AND ra.status IN ('active', 'checked_in', 'checked_out')
            LEFT JOIN rooms r ON r.id = ra.room_id
            WHERE b.user_id = ?
            ORDER BY b.created_at DESC
            """,
            (int(user["user_id"]),),
        ).fetchall()
        return {"bookings": [dict(r) for r in rows]}
    finally:
        conn.close()


@guest_router.get("/api/guest/bookings/{booking_ref}/receipt")
def get_booking_receipt(
    booking_ref: str,
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT b.*, h.hotel_name, h.city_name, h.address, r.room_number, r.category
            FROM bookings b
            JOIN hotels h ON h.hotel_code = b.hotel_code
            LEFT JOIN room_allocations ra ON ra.booking_id = b.id AND ra.status != 'released'
            LEFT JOIN rooms r ON r.id = ra.room_id
            WHERE b.booking_ref = ?
            """,
            (booking_ref,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Booking receipt not found.")
        roles = set(user.get("roles", []))
        if "admin" not in roles and int(row["user_id"] or -1) != int(user["user_id"]):
            raise HTTPException(status_code=403, detail="Not authorized to view this receipt.")
        return {
            "synthetic_receipt": True,
            "disclosure": "SYNTHETIC PROTOTYPE RECEIPT — Not a live TBO production invoice.",
            "receipt": dict(row),
        }
    finally:
        conn.close()


@guest_router.get("/api/guest/saved")
def list_saved_hotels(
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT h.hotel_code, h.hotel_name, h.city_name, h.state, h.star_rating, h.address, sh.created_at AS saved_at
            FROM saved_hotels sh
            JOIN hotels h ON h.hotel_code = sh.hotel_code
            WHERE sh.user_id = ?
            ORDER BY sh.created_at DESC
            """,
            (int(user["user_id"]),),
        ).fetchall()
        return {"saved_hotels": [dict(r) for r in rows]}
    finally:
        conn.close()


@guest_router.post("/api/guest/saved/{hotel_code}")
def save_hotel(
    hotel_code: str,
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        exists = conn.execute("SELECT 1 FROM hotels WHERE hotel_code = ?", (hotel_code,)).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="Hotel not found.")
        conn.execute(
            "INSERT OR IGNORE INTO saved_hotels (user_id, hotel_code, created_at) VALUES (?, ?, ?)",
            (int(user["user_id"]), hotel_code, now_iso()),
        )
        conn.commit()
        return {"status": "saved", "hotel_code": hotel_code}
    finally:
        conn.close()


@guest_router.delete("/api/guest/saved/{hotel_code}")
def remove_saved_hotel(
    hotel_code: str,
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        conn.execute(
            "DELETE FROM saved_hotels WHERE user_id = ? AND hotel_code = ?",
            (int(user["user_id"]), hotel_code),
        )
        conn.commit()
        return {"status": "removed", "hotel_code": hotel_code}
    finally:
        conn.close()


class GuestReviewCreateRequest(BaseModel):
    booking_id: int
    cleanliness: int = Field(ge=1, le=5)
    staff: int = Field(ge=1, le=5)
    food: int = Field(ge=1, le=5)
    comfort: int = Field(ge=1, le=5)
    location: int = Field(ge=1, le=5)
    value_for_money: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=1200)


@guest_router.get("/api/guest/reviews")
def list_my_reviews(
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT gr.*, h.hotel_name, b.booking_ref, rr.response_text
            FROM guest_reviews gr
            JOIN hotels h ON h.hotel_code = gr.hotel_code
            JOIN bookings b ON b.id = gr.booking_id
            LEFT JOIN review_responses rr ON rr.review_id = gr.id
            WHERE gr.user_id = ?
            ORDER BY gr.created_at DESC
            """,
            (int(user["user_id"]),),
        ).fetchall()
        eligible = conn.execute(
            """
            SELECT b.id AS booking_id, b.booking_ref, b.hotel_code, h.hotel_name, b.check_in, b.check_out
            FROM bookings b
            JOIN hotels h ON h.hotel_code = b.hotel_code
            WHERE b.user_id = ? AND b.status = 'checked_out'
              AND NOT EXISTS (SELECT 1 FROM guest_reviews gr WHERE gr.booking_id = b.id)
            ORDER BY b.check_out DESC
            """,
            (int(user["user_id"]),),
        ).fetchall()
        return {
            "reviews": [dict(r) for r in rows],
            "eligible_bookings": [dict(e) for e in eligible],
        }
    finally:
        conn.close()


@guest_router.post("/api/guest/reviews", status_code=201)
def submit_guest_review(
    payload: GuestReviewCreateRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    """Allow verified guests with completed (checked_out) bookings to submit a single review."""
    db_path = ensure_pms_db(request)
    now = now_iso()
    conn = get_connection(db_path)
    try:
        bk = conn.execute("SELECT * FROM bookings WHERE id = ?", (payload.booking_id,)).fetchone()
        if bk is None:
            raise HTTPException(status_code=404, detail="Booking not found.")
        if int(bk["user_id"] or -1) != int(user["user_id"]):
            raise HTTPException(status_code=403, detail="You can only review your own completed bookings.")
        if bk["status"] != "checked_out":
            raise HTTPException(
                status_code=409,
                detail=f"Feedback is only permitted after checkout (current status: {bk['status']}).",
            )
        dup = conn.execute(
            "SELECT id FROM guest_reviews WHERE booking_id = ?", (payload.booking_id,)
        ).fetchone()
        if dup is not None:
            raise HTTPException(status_code=409, detail="A review has already been submitted for this booking.")

        overall = round(
            (
                payload.cleanliness
                + payload.staff
                + payload.food
                + payload.comfort
                + payload.location
                + payload.value_for_money
            )
            / 6.0,
            2,
        )
        clean_comment = sanitize_ugc(payload.comment, 1200)
        cur = conn.execute(
            """
            INSERT INTO guest_reviews (
                booking_id, hotel_code, user_id,
                cleanliness, staff, food, comfort, location, value_for_money,
                overall_rating, comment, moderation_status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'approved', ?, ?)
            """,
            (
                payload.booking_id,
                str(bk["hotel_code"]),
                int(user["user_id"]),
                payload.cleanliness,
                payload.staff,
                payload.food,
                payload.comfort,
                payload.location,
                payload.value_for_money,
                overall,
                clean_comment,
                now,
                now,
            ),
        )
        rev_id = int(cur.lastrowid)
        record_audit_log(
            conn,
            actor_user_id=int(user["user_id"]),
            actor_role=user["primary_role"],
            action="GUEST_REVIEW_SUBMITTED",
            resource_type="guest_review",
            resource_id=str(rev_id),
            details={"booking_id": payload.booking_id, "overall_rating": overall},
        )
        conn.commit()
        row = conn.execute("SELECT * FROM guest_reviews WHERE id = ?", (rev_id,)).fetchone()
        return {"status": "submitted", "review": dict(row)}
    finally:
        conn.close()


# ============================================================
# ADMIN GOVERNANCE ENDPOINTS (Milestone 3.3E)
# ============================================================
class AdminProvisionUserRequest(BaseModel):
    email: str = Field(min_length=5, max_length=160)
    full_name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=8, max_length=128)
    role: Literal["guest", "travel_agent", "hotel_owner", "admin", "executive"]
    phone: str = Field(default="", max_length=32)


class AdminUserStatusRequest(BaseModel):
    account_status: Literal["active", "pending_approval", "suspended", "rejected"]


class AdminOwnerAssignmentRequest(BaseModel):
    user_id: int
    hotel_code: str
    approval_status: Literal["approved", "pending", "revoked"] = "approved"


class AdminPropertyApprovalRequest(BaseModel):
    approval_status: Literal["approved", "pending", "rejected"]


class AdminReviewModerationRequest(BaseModel):
    moderation_status: Literal["approved", "flagged", "hidden"]


@admin_router.get("/users")
def admin_list_users(
    request: Request,
    _admin: dict[str, Any] = Depends(_admin_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT u.id, u.email, u.full_name, u.account_status, u.phone, u.is_synthetic, u.created_at,
                   GROUP_CONCAT(r.name, ',') AS roles_csv
            FROM users u
            LEFT JOIN user_roles ur ON ur.user_id = u.id
            LEFT JOIN roles r ON r.id = ur.role_id
            GROUP BY u.id
            ORDER BY u.created_at DESC
            """
        ).fetchall()
        users = []
        for r in rows:
            d = dict(r)
            d["roles"] = [x for x in (d.pop("roles_csv") or "").split(",") if x]
            users.append(d)
        return {"count": len(users), "users": users}
    finally:
        conn.close()


@admin_router.post("/users", status_code=201)
def admin_provision_user(
    payload: AdminProvisionUserRequest,
    request: Request,
    admin: dict[str, Any] = Depends(_admin_dep),
) -> dict[str, Any]:
    """Authorized administrative provisioning for admin, executive, or other accounts."""
    db_path = ensure_pms_db(request)
    now = now_iso()
    email = payload.email.strip().lower()
    pw_hash = hash_password(payload.password)
    conn = get_connection(db_path)
    try:
        if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
            raise HTTPException(status_code=409, detail="Email already registered.")
        cur = conn.execute(
            """
            INSERT INTO users (email, full_name, password_hash, account_status, phone, is_synthetic, created_at, updated_at)
            VALUES (?, ?, ?, 'active', ?, 0, ?, ?)
            """,
            (email, sanitize_ugc(payload.full_name, 120), pw_hash, sanitize_ugc(payload.phone, 32), now, now),
        )
        uid = int(cur.lastrowid)
        role_row = conn.execute("SELECT id FROM roles WHERE name = ?", (payload.role,)).fetchone()
        conn.execute(
            "INSERT INTO user_roles (user_id, role_id, assigned_by, assigned_at) VALUES (?, ?, ?, ?)",
            (uid, int(role_row["id"]), admin.get("user_id"), now),
        )
        record_audit_log(
            conn,
            actor_user_id=admin.get("user_id"),
            actor_role="admin",
            action="ADMIN_PROVISIONED_USER",
            resource_type="user",
            resource_id=str(uid),
            details={"email": email, "role": payload.role},
        )
        conn.commit()
        return {"status": "provisioned", "user_id": uid, "email": email, "role": payload.role}
    finally:
        conn.close()


@admin_router.patch("/users/{user_id}/status")
def admin_update_user_status(
    user_id: int,
    payload: AdminUserStatusRequest,
    request: Request,
    admin: dict[str, Any] = Depends(_admin_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    now = now_iso()
    conn = get_connection(db_path)
    try:
        u = conn.execute("SELECT id, email FROM users WHERE id = ?", (user_id,)).fetchone()
        if u is None:
            raise HTTPException(status_code=404, detail="User not found.")
        conn.execute(
            "UPDATE users SET account_status = ?, updated_at = ? WHERE id = ?",
            (payload.account_status, now, user_id),
        )
        if payload.account_status in ("suspended", "rejected"):
            conn.execute("UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL", (now, user_id))
        conn.execute(
            "INSERT INTO notifications (user_id, category, title, message, is_read, created_at) VALUES (?, 'account', 'Account Status Updated', ?, 0, ?)",
            (user_id, f"Your account status was updated to '{payload.account_status}'.", now),
        )
        record_audit_log(
            conn,
            actor_user_id=admin.get("user_id"),
            actor_role="admin",
            action="ADMIN_USER_STATUS_UPDATED",
            resource_type="user",
            resource_id=str(user_id),
            details={"account_status": payload.account_status},
        )
        conn.commit()
        return {"status": "updated", "user_id": user_id, "account_status": payload.account_status}
    finally:
        conn.close()


@admin_router.post("/owner-assignments")
def admin_assign_owner_property(
    payload: AdminOwnerAssignmentRequest,
    request: Request,
    admin: dict[str, Any] = Depends(_admin_dep),
) -> dict[str, Any]:
    """Assign an owner to a property; blocks assigning real-world Kaggle properties to synthetic owners."""
    db_path = ensure_pms_db(request)
    now = now_iso()
    conn = get_connection(db_path)
    try:
        u = conn.execute("SELECT id, is_synthetic FROM users WHERE id = ?", (payload.user_id,)).fetchone()
        if u is None:
            raise HTTPException(status_code=404, detail="User not found.")
        h = conn.execute(
            "SELECT hotel_code, data_source FROM hotels WHERE hotel_code = ?",
            (payload.hotel_code,),
        ).fetchone()
        if h is None:
            raise HTTPException(status_code=404, detail="Property not found.")
        if int(u["is_synthetic"]) == 1 and h["data_source"] != "SYNTHETIC":
            raise HTTPException(
                status_code=403,
                detail="Synthetic demo owner accounts cannot be assigned ownership of real-world catalog properties.",
            )

        conn.execute(
            """
            INSERT INTO hotel_owners (user_id, hotel_code, approval_status, approved_by, is_synthetic, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, hotel_code) DO UPDATE SET
                approval_status = excluded.approval_status,
                approved_by = excluded.approved_by
            """,
            (
                payload.user_id,
                payload.hotel_code,
                payload.approval_status,
                admin.get("user_id"),
                int(u["is_synthetic"]),
                now,
            ),
        )
        record_audit_log(
            conn,
            actor_user_id=admin.get("user_id"),
            actor_role="admin",
            action="OWNER_PROPERTY_ASSIGNED",
            resource_type="hotel_owner",
            resource_id=f"{payload.user_id}:{payload.hotel_code}",
            details={"approval_status": payload.approval_status},
        )
        conn.commit()
        return {"status": "assigned", "user_id": payload.user_id, "hotel_code": payload.hotel_code, "approval_status": payload.approval_status}
    finally:
        conn.close()


@admin_router.get("/properties")
def admin_list_properties(
    request: Request,
    _admin: dict[str, Any] = Depends(_admin_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT h.hotel_code, h.hotel_name, h.city_name, h.state, h.star_rating,
                   h.data_source, h.approval_status,
                   (SELECT COUNT(*) FROM rooms r WHERE r.hotel_code = h.hotel_code AND r.is_active = 1) AS active_rooms
            FROM hotels h
            WHERE h.data_source = 'SYNTHETIC' OR h.approval_status != 'approved'
            ORDER BY CASE WHEN h.approval_status = 'pending' THEN 0 ELSE 1 END, h.hotel_name
            LIMIT 80
            """
        ).fetchall()
        assignments = conn.execute(
            """
            SELECT ho.*, u.email AS owner_email, u.full_name AS owner_name, h.hotel_name
            FROM hotel_owners ho
            JOIN users u ON u.id = ho.user_id
            JOIN hotels h ON h.hotel_code = ho.hotel_code
            ORDER BY ho.created_at DESC
            """
        ).fetchall()
        return {"properties": [dict(r) for r in rows], "assignments": [dict(a) for a in assignments]}
    finally:
        conn.close()


@admin_router.patch("/properties/{hotel_code}/approval")
def admin_approve_property(
    hotel_code: str,
    payload: AdminPropertyApprovalRequest,
    request: Request,
    admin: dict[str, Any] = Depends(_admin_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        conn.execute("UPDATE hotels SET approval_status = ? WHERE hotel_code = ?", (payload.approval_status, hotel_code))
        if payload.approval_status == "approved":
            conn.execute(
                "UPDATE hotel_owners SET approval_status = 'approved', approved_by = ? WHERE hotel_code = ? AND approval_status = 'pending'",
                (admin.get("user_id"), hotel_code),
            )
        record_audit_log(
            conn,
            actor_user_id=admin.get("user_id"),
            actor_role="admin",
            action="PROPERTY_APPROVAL_UPDATED",
            resource_type="hotel",
            resource_id=hotel_code,
            details={"approval_status": payload.approval_status},
        )
        conn.commit()
        return {"status": "updated", "hotel_code": hotel_code, "approval_status": payload.approval_status}
    finally:
        conn.close()


@admin_router.get("/bookings")
def admin_list_bookings(
    request: Request,
    _admin: dict[str, Any] = Depends(_admin_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT b.*, h.hotel_name, r.room_number
            FROM bookings b
            JOIN hotels h ON h.hotel_code = b.hotel_code
            LEFT JOIN room_allocations ra ON ra.booking_id = b.id AND ra.status != 'released'
            LEFT JOIN rooms r ON r.id = ra.room_id
            ORDER BY b.created_at DESC LIMIT 100
            """
        ).fetchall()
        return {"bookings": [dict(r) for r in rows]}
    finally:
        conn.close()


@admin_router.get("/maintenance")
def admin_maintenance_overview(
    request: Request,
    _admin: dict[str, Any] = Depends(_admin_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT m.*, h.hotel_name, r.room_number
            FROM maintenance_requests m
            JOIN hotels h ON h.hotel_code = m.hotel_code
            JOIN rooms r ON r.id = m.room_id
            ORDER BY m.created_at DESC LIMIT 100
            """
        ).fetchall()
        return {"maintenance": [dict(r) for r in rows]}
    finally:
        conn.close()


@admin_router.get("/reviews")
def admin_list_reviews(
    request: Request,
    _admin: dict[str, Any] = Depends(_admin_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT gr.*, h.hotel_name, u.email AS guest_email, b.booking_ref, rr.response_text
            FROM guest_reviews gr
            JOIN hotels h ON h.hotel_code = gr.hotel_code
            JOIN users u ON u.id = gr.user_id
            JOIN bookings b ON b.id = gr.booking_id
            LEFT JOIN review_responses rr ON rr.review_id = gr.id
            ORDER BY gr.created_at DESC LIMIT 100
            """
        ).fetchall()
        return {"reviews": [dict(r) for r in rows]}
    finally:
        conn.close()


@admin_router.patch("/reviews/{review_id}/moderate")
def admin_moderate_review(
    review_id: int,
    payload: AdminReviewModerationRequest,
    request: Request,
    admin: dict[str, Any] = Depends(_admin_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    now = now_iso()
    conn = get_connection(db_path)
    try:
        rev = conn.execute("SELECT id FROM guest_reviews WHERE id = ?", (review_id,)).fetchone()
        if rev is None:
            raise HTTPException(status_code=404, detail="Review not found.")
        conn.execute(
            "UPDATE guest_reviews SET moderation_status = ?, moderated_by = ?, updated_at = ? WHERE id = ?",
            (payload.moderation_status, admin.get("user_id"), now, review_id),
        )
        record_audit_log(
            conn,
            actor_user_id=admin.get("user_id"),
            actor_role="admin",
            action="REVIEW_MODERATED",
            resource_type="guest_review",
            resource_id=str(review_id),
            details={"moderation_status": payload.moderation_status},
        )
        conn.commit()
        return {"status": "moderated", "review_id": review_id, "moderation_status": payload.moderation_status}
    finally:
        conn.close()


@admin_router.get("/audit-logs")
def admin_audit_logs(
    request: Request,
    _admin: dict[str, Any] = Depends(_admin_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT 150"
        ).fetchall()
        return {"audit_logs": [dict(r) for r in rows]}
    finally:
        conn.close()
