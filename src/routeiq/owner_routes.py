"""Authenticated Hotel Owner Portal API routes (Milestones 3.3C, 3.3D, 3.3E).

Every endpoint enforces strict server-side property ownership isolation via
`assert_owner_property_access(conn, user=user, hotel_code=...)`.
Client-provided owner identifiers are never trusted.
"""

from __future__ import annotations

from datetime import date, timedelta
import json
import sqlite3
from typing import Any, Literal
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from routeiq.auth_routes import ensure_pms_db, require_app_roles
from routeiq.db import get_connection
from routeiq.pms_service import (
    allocate_room_transactional,
    create_notification_safe,
    is_room_eligible_for_dates,
    now_iso,
    sanitize_ugc,
    validate_date_range,
)
from routeiq.pricing import DEFAULT_CHILD_BANDS, get_property_pricing_rule
from routeiq.session_auth import assert_owner_property_access, record_audit_log

router = APIRouter(prefix="/api/owner", tags=["hotel-owner"])

_owner_dep = require_app_roles({"hotel_owner", "admin"})


def _get_accessible_hotel_codes(conn: sqlite3.Connection, user: dict[str, Any]) -> list[str]:
    if "admin" in set(user.get("roles", [])):
        rows = conn.execute(
            "SELECT hotel_code FROM hotels WHERE data_source = 'SYNTHETIC' ORDER BY hotel_code LIMIT 25"
        ).fetchall()
        return [str(r["hotel_code"]) for r in rows]
    rows = conn.execute(
        "SELECT hotel_code FROM hotel_owners WHERE user_id = ? AND approval_status = 'approved' ORDER BY hotel_code",
        (int(user["user_id"]),),
    ).fetchall()
    return [str(r["hotel_code"]) for r in rows]


def _resolve_target_hotel(conn: sqlite3.Connection, user: dict[str, Any], hotel_code: str | None) -> str:
    if hotel_code:
        assert_owner_property_access(conn, user=user, hotel_code=hotel_code)
        return hotel_code
    codes = _get_accessible_hotel_codes(conn, user)
    if not codes:
        raise HTTPException(status_code=403, detail="No approved properties assigned to this owner account.")
    return codes[0]


# ============================================================
# DASHBOARD & PROPERTIES (Milestone 3.3C)
# ============================================================
@router.get("/dashboard")
def owner_dashboard(
    request: Request,
    hotel_code: str | None = Query(default=None),
    as_of: str | None = Query(default=None),
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    """Calculate all Owner Dashboard KPIs strictly from live SQLite records."""
    db_path = ensure_pms_db(request)
    today_str = as_of or date.today().isoformat()
    conn = get_connection(db_path)
    try:
        if hotel_code:
            assert_owner_property_access(conn, user=user, hotel_code=hotel_code)
            codes = [hotel_code]
        else:
            codes = _get_accessible_hotel_codes(conn, user)

        if not codes:
            return {
                "properties": [],
                "metrics": {
                    "total_rooms": 0,
                    "available_rooms": 0,
                    "occupied_rooms": 0,
                    "reserved_rooms": 0,
                    "maintenance_blocks": 0,
                    "todays_arrivals": 0,
                    "todays_departures": 0,
                    "occupancy_rate_pct": 0.0,
                    "recorded_booking_value_minor": 0,
                    "average_verified_rating": None,
                    "verified_review_count": 0,
                },
            }

        ph = ",".join("?" for _ in codes)
        total_rooms = int(
            conn.execute(
                f"SELECT COUNT(*) FROM rooms WHERE hotel_code IN ({ph}) AND is_active = 1",
                codes,
            ).fetchone()[0]
        )
        occupied_rooms = int(
            conn.execute(
                f"""
                SELECT COUNT(DISTINCT room_id) FROM room_allocations
                WHERE hotel_code IN ({ph}) AND status = 'checked_in'
                """,
                codes,
            ).fetchone()[0]
        )
        reserved_rooms = int(
            conn.execute(
                f"""
                SELECT COUNT(DISTINCT room_id) FROM room_allocations
                WHERE hotel_code IN ({ph}) AND status = 'active'
                  AND check_in <= ? AND check_out > ?
                """,
                [*codes, today_str, today_str],
            ).fetchone()[0]
        )
        maintenance_blocks = int(
            conn.execute(
                f"""
                SELECT COUNT(DISTINCT room_id) FROM room_blocks
                WHERE hotel_code IN ({ph}) AND status = 'active'
                  AND start_date <= ? AND end_date > ?
                """,
                [*codes, today_str, today_str],
            ).fetchone()[0]
        )
        out_of_service_rooms = int(
            conn.execute(
                f"""
                SELECT COUNT(*) FROM rooms
                WHERE hotel_code IN ({ph}) AND is_active = 1 AND room_condition = 'out_of_service'
                """,
                codes,
            ).fetchone()[0]
        )
        todays_arrivals = int(
            conn.execute(
                f"""
                SELECT COUNT(*) FROM bookings
                WHERE hotel_code IN ({ph}) AND check_in = ? AND status IN ('confirmed', 'checked_in')
                """,
                [*codes, today_str],
            ).fetchone()[0]
        )
        todays_departures = int(
            conn.execute(
                f"""
                SELECT COUNT(*) FROM bookings
                WHERE hotel_code IN ({ph}) AND check_out = ? AND status IN ('checked_in', 'checked_out')
                """,
                [*codes, today_str],
            ).fetchone()[0]
        )
        recorded_value_minor = int(
            conn.execute(
                f"""
                SELECT COALESCE(SUM(total_minor), 0) FROM bookings
                WHERE hotel_code IN ({ph}) AND status IN ('confirmed', 'checked_in', 'checked_out')
                """,
                codes,
            ).fetchone()[0]
        )
        rev_row = conn.execute(
            f"""
            SELECT AVG(overall_rating) AS avg_rating, COUNT(*) AS cnt
            FROM guest_reviews
            WHERE hotel_code IN ({ph}) AND moderation_status = 'approved'
            """,
            codes,
        ).fetchone()

        unavailable = min(total_rooms, occupied_rooms + reserved_rooms + max(maintenance_blocks, out_of_service_rooms))
        available_rooms = max(0, total_rooms - unavailable)
        occupancy_rate_pct = round(((occupied_rooms + reserved_rooms) / total_rooms) * 100.0, 1) if total_rooms > 0 else 0.0

        props = conn.execute(
            f"""
            SELECT hotel_code, hotel_name, city_name, state, star_rating, data_source, approval_status
            FROM hotels WHERE hotel_code IN ({ph}) ORDER BY hotel_name
            """,
            codes,
        ).fetchall()

        return {
            "as_of": today_str,
            "properties": [dict(p) for p in props],
            "metrics": {
                "total_rooms": total_rooms,
                "available_rooms": available_rooms,
                "occupied_rooms": occupied_rooms,
                "reserved_rooms": reserved_rooms,
                "maintenance_blocks": maintenance_blocks,
                "todays_arrivals": todays_arrivals,
                "todays_departures": todays_departures,
                "occupancy_rate_pct": occupancy_rate_pct,
                "recorded_booking_value_minor": recorded_value_minor,
                "average_verified_rating": round(float(rev_row["avg_rating"]), 2) if rev_row["avg_rating"] is not None else None,
                "verified_review_count": int(rev_row["cnt"]),
            },
        }
    finally:
        conn.close()


class NewPropertyRequest(BaseModel):
    hotel_name: str = Field(min_length=3, max_length=120)
    city_name: str = Field(min_length=2, max_length=80)
    state: str = Field(default="", max_length=80)
    mandal_locality: str = Field(default="", max_length=80)
    star_rating: int = Field(default=3, ge=1, le=5)
    address: str = Field(min_length=5, max_length=200)
    lat: float = Field(default=12.9716, ge=-90.0, le=90.0)
    lon: float = Field(default=77.5946, ge=-180.0, le=180.0)
    food: bool = True
    spa: bool = False
    pool: bool = False


@router.get("/properties")
def list_owner_properties(
    request: Request,
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        if "admin" in set(user.get("roles", [])):
            rows = conn.execute(
                """
                SELECT h.hotel_code, h.hotel_name, h.city_name, h.state, h.mandal_locality,
                       h.star_rating, h.address, h.data_source, h.approval_status,
                       'approved' AS ownership_status,
                       (SELECT COUNT(*) FROM rooms r WHERE r.hotel_code = h.hotel_code AND r.is_active = 1) AS active_rooms
                FROM hotels h
                WHERE h.data_source = 'SYNTHETIC'
                ORDER BY h.hotel_name LIMIT 30
                """
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT h.hotel_code, h.hotel_name, h.city_name, h.state, h.mandal_locality,
                       h.star_rating, h.address, h.data_source, h.approval_status,
                       ho.approval_status AS ownership_status,
                       (SELECT COUNT(*) FROM rooms r WHERE r.hotel_code = h.hotel_code AND r.is_active = 1) AS active_rooms
                FROM hotel_owners ho
                JOIN hotels h ON h.hotel_code = ho.hotel_code
                WHERE ho.user_id = ?
                ORDER BY h.hotel_name
                """,
                (int(user["user_id"]),),
            ).fetchall()
        return {"properties": [dict(r) for r in rows]}
    finally:
        conn.close()


@router.post("/properties", status_code=201)
def submit_owner_property(
    payload: NewPropertyRequest,
    request: Request,
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    """Submit a new synthetic demo property (enters pending admin approval)."""
    db_path = ensure_pms_db(request)
    now = now_iso()
    code = f"HTL_OWN_{uuid.uuid4().hex[:6].upper()}"
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT INTO hotels (
                hotel_code, hotel_name, city_name, state, mandal_locality,
                star_rating, facilities_json, nearby_attractions, address,
                lat, lon, data_source, country_name, description, approval_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'SYNTHETIC', 'India', 'Owner-submitted synthetic demo property', 'pending')
            """,
            (
                code,
                sanitize_ugc(payload.hotel_name, 120),
                sanitize_ugc(payload.city_name, 80),
                sanitize_ugc(payload.state, 80),
                sanitize_ugc(payload.mandal_locality or payload.city_name, 80),
                payload.star_rating,
                json.dumps({"food": payload.food, "spa": payload.spa, "pool": payload.pool}),
                f"Central {sanitize_ugc(payload.city_name, 60)}",
                sanitize_ugc(payload.address, 200),
                payload.lat,
                payload.lon,
            ),
        )
        if user.get("user_id") is not None:
            conn.execute(
                """
                INSERT INTO hotel_owners (user_id, hotel_code, approval_status, is_synthetic, created_at)
                VALUES (?, ?, 'pending', 1, ?)
                """,
                (int(user["user_id"]), code, now),
            )
        record_audit_log(
            conn,
            actor_user_id=user.get("user_id"),
            actor_role=user["primary_role"],
            action="PROPERTY_SUBMITTED",
            resource_type="hotel",
            resource_id=code,
            details={"hotel_name": payload.hotel_name, "approval_status": "pending"},
        )
        conn.commit()
        return {"status": "pending_approval", "hotel_code": code}
    finally:
        conn.close()


# ============================================================
# ROOM INVENTORY MANAGEMENT (Milestone 3.3C)
# ============================================================
class RoomCreateRequest(BaseModel):
    hotel_code: str
    room_number: str = Field(min_length=1, max_length=24)
    floor: int = Field(default=1, ge=0, le=100)
    category: str = Field(min_length=2, max_length=60)
    ac_type: Literal["ac", "non_ac"] = "ac"
    bed_type: str = Field(default="king", min_length=2, max_length=40)
    max_adults: int = Field(default=2, ge=1, le=10)
    max_children: int = Field(default=1, ge=0, le=8)
    max_occupancy: int = Field(default=3, ge=1, le=14)
    base_price_minor: int = Field(ge=10000)
    currency: str = Field(default="INR", min_length=3, max_length=6)
    wifi: bool = True
    television: bool = True
    bathroom_type: str = Field(default="attached_rain_shower", max_length=60)
    accessible: bool = False
    balcony: bool = False
    smoking_policy: Literal["non_smoking", "smoking"] = "non_smoking"
    room_service: bool = True
    room_condition: Literal["clean_ready", "needs_cleaning", "inspection_pending", "out_of_service"] = "clean_ready"
    image_url: str = Field(default="/static/img/hotel-room.svg", max_length=200)


class RoomUpdateRequest(BaseModel):
    floor: int | None = Field(default=None, ge=0, le=100)
    category: str | None = Field(default=None, min_length=2, max_length=60)
    ac_type: Literal["ac", "non_ac"] | None = None
    bed_type: str | None = Field(default=None, min_length=2, max_length=40)
    max_adults: int | None = Field(default=None, ge=1, le=10)
    max_children: int | None = Field(default=None, ge=0, le=8)
    max_occupancy: int | None = Field(default=None, ge=1, le=14)
    base_price_minor: int | None = Field(default=None, ge=10000)
    wifi: bool | None = None
    television: bool | None = None
    bathroom_type: str | None = None
    accessible: bool | None = None
    balcony: bool | None = None
    smoking_policy: Literal["non_smoking", "smoking"] | None = None
    room_service: bool | None = None
    room_condition: Literal["clean_ready", "needs_cleaning", "inspection_pending", "out_of_service"] | None = None
    is_active: bool | None = None


@router.get("/rooms")
def list_owner_rooms(
    request: Request,
    hotel_code: str | None = Query(default=None),
    check_in: str | None = Query(default=None),
    check_out: str | None = Query(default=None),
    include_inactive: bool = Query(default=True),
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    """List rooms separating physical room_condition from date-range booking availability."""
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        target = _resolve_target_hotel(conn, user, hotel_code)
        sql = "SELECT * FROM rooms WHERE hotel_code = ?"
        if not include_inactive:
            sql += " AND is_active = 1"
        sql += " ORDER BY floor ASC, room_number ASC"
        rows = conn.execute(sql, (target,)).fetchall()

        d_in = check_in or date.today().isoformat()
        d_out = check_out or (date.fromisoformat(d_in) + timedelta(days=1)).isoformat()
        validate_date_range(d_in, d_out)

        result: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            avail, reason = is_room_eligible_for_dates(
                conn,
                room=r,
                check_in=d_in,
                check_out=d_out,
                adults=1,
                children=0,
                require_clean_ready=False,
            )
            d["available_for_dates"] = avail
            d["availability_note"] = reason
            result.append(d)
        return {"hotel_code": target, "check_in": d_in, "check_out": d_out, "rooms": result}
    finally:
        conn.close()


@router.post("/rooms", status_code=201)
def create_owner_room(
    payload: RoomCreateRequest,
    request: Request,
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    if payload.max_occupancy < payload.max_adults:
        raise HTTPException(status_code=422, detail="max_occupancy cannot be less than max_adults.")
    now = now_iso()
    conn = get_connection(db_path)
    try:
        assert_owner_property_access(conn, user=user, hotel_code=payload.hotel_code)
        rnum = payload.room_number.strip()
        dup = conn.execute(
            "SELECT id FROM rooms WHERE hotel_code = ? AND room_number = ?",
            (payload.hotel_code, rnum),
        ).fetchone()
        if dup is not None:
            raise HTTPException(
                status_code=409,
                detail=f"Room number '{rnum}' already exists in property '{payload.hotel_code}'.",
            )

        # Link or create matching room_type
        rt_name = f"{payload.category.strip()} {'AC' if payload.ac_type == 'ac' else 'Non-AC'}"
        conn.execute(
            """
            INSERT OR IGNORE INTO room_types (
                hotel_code, name, category, ac_type, bed_type,
                max_adults, max_children, max_occupancy, base_price_minor,
                currency, description, is_active, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 1, ?)
            """,
            (
                payload.hotel_code,
                rt_name,
                sanitize_ugc(payload.category, 60),
                payload.ac_type,
                sanitize_ugc(payload.bed_type, 40),
                payload.max_adults,
                payload.max_children,
                payload.max_occupancy,
                payload.base_price_minor,
                payload.currency.upper(),
                now,
            ),
        )
        rt_row = conn.execute(
            "SELECT id FROM room_types WHERE hotel_code = ? AND name = ?",
            (payload.hotel_code, rt_name),
        ).fetchone()
        rt_id = int(rt_row["id"]) if rt_row else None

        cur = conn.execute(
            """
            INSERT INTO rooms (
                hotel_code, room_type_id, room_number, floor, category, ac_type, bed_type,
                max_adults, max_children, max_occupancy, base_price_minor, currency,
                wifi, television, bathroom_type, accessible, balcony, smoking_policy,
                room_service, room_condition, image_url, is_active, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                payload.hotel_code,
                rt_id,
                rnum,
                payload.floor,
                sanitize_ugc(payload.category, 60),
                payload.ac_type,
                sanitize_ugc(payload.bed_type, 40),
                payload.max_adults,
                payload.max_children,
                payload.max_occupancy,
                payload.base_price_minor,
                payload.currency.upper(),
                1 if payload.wifi else 0,
                1 if payload.television else 0,
                sanitize_ugc(payload.bathroom_type, 60),
                1 if payload.accessible else 0,
                1 if payload.balcony else 0,
                payload.smoking_policy,
                1 if payload.room_service else 0,
                payload.room_condition,
                payload.image_url,
                now,
                now,
            ),
        )
        room_id = int(cur.lastrowid)
        for akey, alabel, aval in [
            ("wifi", "High-Speed Wi-Fi", payload.wifi),
            ("tv", "Television", payload.television),
            ("balcony", "Balcony", payload.balcony),
            ("accessible", "Accessible", payload.accessible),
            ("room_service", "Room Service", payload.room_service),
        ]:
            conn.execute(
                "INSERT OR IGNORE INTO room_amenities (room_id, amenity_key, amenity_label, available) VALUES (?, ?, ?, ?)",
                (room_id, akey, alabel, 1 if aval else 0),
            )

        record_audit_log(
            conn,
            actor_user_id=user.get("user_id"),
            actor_role=user["primary_role"],
            action="ROOM_CREATED",
            resource_type="room",
            resource_id=str(room_id),
            details={"hotel_code": payload.hotel_code, "room_number": rnum},
        )
        room_row = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
        conn.commit()
        return {"status": "created", "room": dict(room_row)}
    finally:
        conn.close()


@router.patch("/rooms/{room_id}")
def update_owner_room(
    room_id: int,
    payload: RoomUpdateRequest,
    request: Request,
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
        if room is None:
            raise HTTPException(status_code=404, detail="Room not found.")
        assert_owner_property_access(conn, user=user, hotel_code=str(room["hotel_code"]))

        updates: dict[str, Any] = {}
        data = payload.model_dump(exclude_none=True)
        for k, v in data.items():
            if isinstance(v, bool):
                updates[k] = 1 if v else 0
            elif isinstance(v, str):
                updates[k] = sanitize_ugc(v, 80)
            else:
                updates[k] = v

        if updates:
            updates["updated_at"] = now_iso()
            set_clause = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(
                f"UPDATE rooms SET {set_clause} WHERE id = ?",
                [*updates.values(), room_id],
            )
            record_audit_log(
                conn,
                actor_user_id=user.get("user_id"),
                actor_role=user["primary_role"],
                action="ROOM_UPDATED",
                resource_type="room",
                resource_id=str(room_id),
                details=updates,
            )
            conn.commit()

        updated = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
        return {"status": "updated", "room": dict(updated)}
    finally:
        conn.close()


@router.post("/rooms/{room_id}/deactivate")
def deactivate_owner_room(
    room_id: int,
    request: Request,
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    """Deactivate room without deleting any historical bookings or allocations."""
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        room = conn.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
        if room is None:
            raise HTTPException(status_code=404, detail="Room not found.")
        assert_owner_property_access(conn, user=user, hotel_code=str(room["hotel_code"]))

        conn.execute(
            "UPDATE rooms SET is_active = 0, updated_at = ? WHERE id = ?",
            (now_iso(), room_id),
        )
        record_audit_log(
            conn,
            actor_user_id=user.get("user_id"),
            actor_role=user["primary_role"],
            action="ROOM_DEACTIVATED",
            resource_type="room",
            resource_id=str(room_id),
            details={"hotel_code": room["hotel_code"], "room_number": room["room_number"]},
        )
        conn.commit()
        return {"status": "deactivated", "room_id": room_id}
    finally:
        conn.close()


# ============================================================
# BOOKINGS, ALLOCATIONS & AVAILABILITY CALENDAR (Milestone 3.3D)
# ============================================================
class AllocationRequest(BaseModel):
    booking_id: int
    room_id: int | None = None
    category: str | None = None
    requires_ac: bool | None = None
    allocation_mode: Literal["auto", "manual"] = "auto"


class BookingStatusUpdateRequest(BaseModel):
    status: Literal[
        "pending", "confirmed", "checked_in", "checked_out",
        "cancelled", "no_show", "pending_reconciliation"
    ]


@router.get("/bookings")
def list_owner_bookings(
    request: Request,
    hotel_code: str | None = Query(default=None),
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        target = _resolve_target_hotel(conn, user, hotel_code)
        rows = conn.execute(
            """
            SELECT b.*,
                   ra.id AS allocation_id, ra.room_id, ra.status AS allocation_status,
                   r.room_number, r.category AS allocated_category
            FROM bookings b
            LEFT JOIN room_allocations ra
              ON ra.booking_id = b.id AND ra.status IN ('active', 'checked_in', 'checked_out')
            LEFT JOIN rooms r ON r.id = ra.room_id
            WHERE b.hotel_code = ?
            ORDER BY b.created_at DESC
            """,
            (target,),
        ).fetchall()
        return {"hotel_code": target, "bookings": [dict(r) for r in rows]}
    finally:
        conn.close()


@router.post("/allocations")
def allocate_booking_room(
    payload: AllocationRequest,
    request: Request,
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        bk = conn.execute("SELECT * FROM bookings WHERE id = ?", (payload.booking_id,)).fetchone()
        if bk is None:
            raise HTTPException(status_code=404, detail="Booking not found.")
        assert_owner_property_access(conn, user=user, hotel_code=str(bk["hotel_code"]))

        mode = "manual" if payload.room_id is not None else payload.allocation_mode
        alloc = allocate_room_transactional(
            conn,
            booking_id=payload.booking_id,
            hotel_code=str(bk["hotel_code"]),
            check_in=str(bk["check_in"]),
            check_out=str(bk["check_out"]),
            adults=int(bk["adults"]),
            children=int(bk["children"]),
            category=payload.category,
            requires_ac=payload.requires_ac,
            specific_room_id=payload.room_id,
            allocated_by=user.get("user_id"),
            allocation_mode=mode,
            require_clean_ready=True,
        )
        return {"status": "allocated", "allocation": alloc}
    finally:
        conn.close()


@router.patch("/bookings/{booking_id}/status")
def update_booking_status(
    booking_id: int,
    payload: BookingStatusUpdateRequest,
    request: Request,
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    """Handle check-in, checkout (spawns housekeeping task), cancellation, and no-show."""
    db_path = ensure_pms_db(request)
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        bk = conn.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
        if bk is None:
            conn.rollback()
            raise HTTPException(status_code=404, detail="Booking not found.")
        assert_owner_property_access(conn, user=user, hotel_code=str(bk["hotel_code"]))

        new_status = payload.status
        alloc = conn.execute(
            """
            SELECT * FROM room_allocations
            WHERE booking_id = ? AND status IN ('active', 'checked_in')
            ORDER BY id DESC LIMIT 1
            """,
            (booking_id,),
        ).fetchone()

        hk_task_id: int | None = None
        if new_status == "checked_in":
            if alloc is None:
                conn.rollback()
                raise HTTPException(status_code=409, detail="Allocate a physical room before check-in.")
            conn.execute(
                "UPDATE room_allocations SET status = 'checked_in', updated_at = ? WHERE id = ?",
                (now, int(alloc["id"])),
            )
        elif new_status == "checked_out":
            if alloc is not None:
                conn.execute(
                    "UPDATE room_allocations SET status = 'checked_out', updated_at = ? WHERE id = ?",
                    (now, int(alloc["id"])),
                )
                conn.execute(
                    "UPDATE rooms SET room_condition = 'needs_cleaning', updated_at = ? WHERE id = ?",
                    (now, int(alloc["room_id"])),
                )
                cur_hk = conn.execute(
                    """
                    INSERT INTO housekeeping_tasks (
                        hotel_code, room_id, booking_id, task_type, status, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, 'post_checkout', 'pending', ?, ?, ?)
                    """,
                    (
                        str(bk["hotel_code"]),
                        int(alloc["room_id"]),
                        booking_id,
                        f"Post-checkout turnover for booking {bk['booking_ref']}",
                        now,
                        now,
                    ),
                )
                hk_task_id = int(cur_hk.lastrowid)
        elif new_status in ("cancelled", "no_show"):
            conn.execute(
                "UPDATE room_allocations SET status = 'released', updated_at = ? WHERE booking_id = ? AND status IN ('active', 'checked_in')",
                (now, booking_id),
            )

        conn.execute(
            "UPDATE bookings SET status = ?, updated_at = ? WHERE id = ?",
            (new_status, now, booking_id),
        )
        if bk["user_id"] is not None:
            if new_status == "cancelled":
                create_notification_safe(
                    conn,
                    user_id=int(bk["user_id"]),
                    category="booking_cancelled",
                    title=f"Booking Cancelled: {bk['booking_ref']}",
                    message=f"Your booking {bk['booking_ref']} ({bk['check_in']} to {bk['check_out']}) has been cancelled.",
                    dedup_key=f"bk_cancel:{bk['booking_ref']}",
                )
            elif new_status == "checked_out":
                create_notification_safe(
                    conn,
                    user_id=int(bk["user_id"]),
                    category="review_reminder",
                    title=f"Rate Your Stay: {bk['booking_ref']}",
                    message=f"Thank you for staying with us! Share verified feedback for booking {bk['booking_ref']}.",
                    dedup_key=f"review_rem:{bk['booking_ref']}",
                )
        record_audit_log(
            conn,
            actor_user_id=user.get("user_id"),
            actor_role=user["primary_role"],
            action=f"BOOKING_{new_status.upper()}",
            resource_type="booking",
            resource_id=str(bk["booking_ref"]),
            correlation_id=str(bk["correlation_id"]),
            details={"booking_id": booking_id, "housekeeping_task_id": hk_task_id},
        )
        conn.commit()
        return {
            "status": new_status,
            "booking_id": booking_id,
            "housekeeping_task_id": hk_task_id,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.get("/calendar")
def owner_availability_calendar(
    request: Request,
    hotel_code: str | None = Query(default=None),
    start_date: str | None = Query(default=None),
    days: int = Query(default=7, ge=1, le=31),
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    start = date.fromisoformat(start_date) if start_date else date.today()
    dates = [(start + timedelta(days=i)).isoformat() for i in range(days)]
    end_excl = (start + timedelta(days=days)).isoformat()

    conn = get_connection(db_path)
    try:
        target = _resolve_target_hotel(conn, user, hotel_code)
        rooms = conn.execute(
            "SELECT id, room_number, floor, category, ac_type, room_condition FROM rooms WHERE hotel_code = ? AND is_active = 1 ORDER BY floor, room_number",
            (target,),
        ).fetchall()
        allocs = conn.execute(
            """
            SELECT ra.room_id, ra.check_in, ra.check_out, ra.status, b.booking_ref, b.guest_name
            FROM room_allocations ra
            JOIN bookings b ON b.id = ra.booking_id
            WHERE ra.hotel_code = ? AND ra.status IN ('active', 'checked_in')
              AND ra.check_in < ? AND ra.check_out > ?
            """,
            (target, end_excl, dates[0]),
        ).fetchall()
        blocks = conn.execute(
            """
            SELECT room_id, start_date, end_date, reason
            FROM room_blocks
            WHERE hotel_code = ? AND status = 'active'
              AND start_date < ? AND end_date > ?
            """,
            (target, end_excl, dates[0]),
        ).fetchall()

        grid: list[dict[str, Any]] = []
        for r in rooms:
            rid = int(r["id"])
            cells: list[dict[str, Any]] = []
            for d_str in dates:
                cell_state = "available"
                label = "Open"
                for b in blocks:
                    if int(b["room_id"]) == rid and b["start_date"] <= d_str < b["end_date"]:
                        cell_state = "maintenance"
                        label = f"Maint: {b['reason'][:18]}"
                        break
                if cell_state == "available":
                    for a in allocs:
                        if int(a["room_id"]) == rid and a["check_in"] <= d_str < a["check_out"]:
                            cell_state = "occupied" if a["status"] == "checked_in" else "reserved"
                            label = f"{a['booking_ref']}"
                            break
                cells.append({"date": d_str, "state": cell_state, "label": label})
            grid.append({**dict(r), "days": cells})

        return {"hotel_code": target, "dates": dates, "rooms": grid}
    finally:
        conn.close()


# ============================================================
# MAINTENANCE, ROOM BLOCKS & HOUSEKEEPING (Milestone 3.3D)
# ============================================================
class MaintenanceCreateRequest(BaseModel):
    hotel_code: str
    room_id: int
    category: Literal[
        "electrical", "plumbing", "air_conditioning", "cleaning",
        "furniture", "bathroom", "internet", "other"
    ]
    title: str = Field(min_length=3, max_length=120)
    description: str = Field(default="", max_length=600)
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    assigned_to: str = Field(default="", max_length=80)
    start_date: str
    end_date: str
    block_room: bool = True


class MaintenanceUpdateRequest(BaseModel):
    status: Literal["Reported", "Assigned", "In Progress", "Inspection", "Resolved"]
    assigned_to: str | None = None


class HousekeepingUpdateRequest(BaseModel):
    status: Literal["pending", "in_progress", "completed", "inspected"]
    assigned_to: str | None = None
    notes: str | None = None


@router.get("/maintenance")
def list_maintenance(
    request: Request,
    hotel_code: str | None = Query(default=None),
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        target = _resolve_target_hotel(conn, user, hotel_code)
        reqs = conn.execute(
            """
            SELECT m.*, r.room_number, r.floor
            FROM maintenance_requests m
            JOIN rooms r ON r.id = m.room_id
            WHERE m.hotel_code = ?
            ORDER BY m.created_at DESC
            """,
            (target,),
        ).fetchall()
        blocks = conn.execute(
            """
            SELECT rb.*, r.room_number FROM room_blocks rb
            JOIN rooms r ON r.id = rb.room_id
            WHERE rb.hotel_code = ? AND rb.status = 'active'
            ORDER BY rb.start_date ASC
            """,
            (target,),
        ).fetchall()
        return {
            "hotel_code": target,
            "requests": [dict(x) for x in reqs],
            "active_blocks": [dict(b) for b in blocks],
        }
    finally:
        conn.close()


@router.post("/maintenance", status_code=201)
def create_maintenance_request(
    payload: MaintenanceCreateRequest,
    request: Request,
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    """Create maintenance request & optional room block; refuses to silently invalidate confirmed reservations."""
    db_path = ensure_pms_db(request)
    validate_date_range(payload.start_date, payload.end_date)
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        assert_owner_property_access(conn, user=user, hotel_code=payload.hotel_code)

        room = conn.execute(
            "SELECT * FROM rooms WHERE id = ? AND hotel_code = ?",
            (payload.room_id, payload.hotel_code),
        ).fetchone()
        if room is None:
            conn.rollback()
            raise HTTPException(status_code=404, detail="Room not found in this property.")

        if payload.block_room:
            conflict = conn.execute(
                """
                SELECT ra.id, b.booking_ref, ra.check_in, ra.check_out
                FROM room_allocations ra
                JOIN bookings b ON b.id = ra.booking_id
                WHERE ra.room_id = ?
                  AND ra.status IN ('active', 'checked_in')
                  AND ra.check_in < ?
                  AND ra.check_out > ?
                """,
                (payload.room_id, payload.end_date, payload.start_date),
            ).fetchone()
            if conflict is not None:
                conn.rollback()
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Cannot block room {room['room_number']} for maintenance: overlaps confirmed reservation "
                        f"{conflict['booking_ref']} ({conflict['check_in']} to {conflict['check_out']}). "
                        "Reallocate the guest first."
                    ),
                )

        cur = conn.execute(
            """
            INSERT INTO maintenance_requests (
                hotel_code, room_id, category, title, description, priority,
                status, reported_by, assigned_to, start_date, end_date, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'Reported', ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.hotel_code,
                payload.room_id,
                payload.category,
                sanitize_ugc(payload.title, 120),
                sanitize_ugc(payload.description, 600),
                payload.priority,
                user.get("user_id"),
                sanitize_ugc(payload.assigned_to, 80),
                payload.start_date,
                payload.end_date,
                now,
                now,
            ),
        )
        m_id = int(cur.lastrowid)
        block_id: int | None = None
        if payload.block_room:
            bcur = conn.execute(
                """
                INSERT INTO room_blocks (
                    hotel_code, room_id, maintenance_request_id, reason,
                    start_date, end_date, status, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?)
                """,
                (
                    payload.hotel_code,
                    payload.room_id,
                    m_id,
                    f"[{payload.category}] {sanitize_ugc(payload.title, 80)}",
                    payload.start_date,
                    payload.end_date,
                    user.get("user_id"),
                    now,
                ),
            )
            block_id = int(bcur.lastrowid)

        record_audit_log(
            conn,
            actor_user_id=user.get("user_id"),
            actor_role=user["primary_role"],
            action="MAINTENANCE_CREATED",
            resource_type="maintenance_request",
            resource_id=str(m_id),
            details={"room_id": payload.room_id, "block_id": block_id, "priority": payload.priority},
        )
        if user.get("user_id") is not None:
            create_notification_safe(
                conn,
                user_id=int(user["user_id"]),
                category="maintenance",
                title=f"Maintenance Logged: Room {room['room_number']}",
                message=f"[{payload.category}] {sanitize_ugc(payload.title, 80)} ({payload.start_date} to {payload.end_date}).",
                dedup_key=f"maint_created:{m_id}",
            )
        row = conn.execute("SELECT * FROM maintenance_requests WHERE id = ?", (m_id,)).fetchone()
        conn.commit()
        return {"status": "created", "maintenance": dict(row), "room_block_id": block_id}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.patch("/maintenance/{req_id}")
def update_maintenance_status(
    req_id: int,
    payload: MaintenanceUpdateRequest,
    request: Request,
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    now = now_iso()
    conn = get_connection(db_path)
    try:
        m = conn.execute("SELECT * FROM maintenance_requests WHERE id = ?", (req_id,)).fetchone()
        if m is None:
            raise HTTPException(status_code=404, detail="Maintenance request not found.")
        assert_owner_property_access(conn, user=user, hotel_code=str(m["hotel_code"]))

        assigned = sanitize_ugc(payload.assigned_to, 80) if payload.assigned_to is not None else m["assigned_to"]
        conn.execute(
            "UPDATE maintenance_requests SET status = ?, assigned_to = ?, updated_at = ? WHERE id = ?",
            (payload.status, assigned, now, req_id),
        )
        if payload.status == "Resolved":
            conn.execute(
                "UPDATE room_blocks SET status = 'released' WHERE maintenance_request_id = ?",
                (req_id,),
            )
            conn.execute(
                "UPDATE rooms SET room_condition = 'clean_ready', updated_at = ? WHERE id = ? AND room_condition = 'out_of_service'",
                (now, int(m["room_id"])),
            )
        record_audit_log(
            conn,
            actor_user_id=user.get("user_id"),
            actor_role=user["primary_role"],
            action="MAINTENANCE_UPDATED",
            resource_type="maintenance_request",
            resource_id=str(req_id),
            details={"status": payload.status},
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM maintenance_requests WHERE id = ?", (req_id,)).fetchone()
        return {"status": "updated", "maintenance": dict(updated)}
    finally:
        conn.close()


@router.get("/housekeeping")
def list_housekeeping(
    request: Request,
    hotel_code: str | None = Query(default=None),
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        target = _resolve_target_hotel(conn, user, hotel_code)
        rows = conn.execute(
            """
            SELECT h.*, r.room_number, r.floor, r.room_condition
            FROM housekeeping_tasks h
            JOIN rooms r ON r.id = h.room_id
            WHERE h.hotel_code = ?
            ORDER BY h.created_at DESC
            """,
            (target,),
        ).fetchall()
        return {"hotel_code": target, "tasks": [dict(r) for r in rows]}
    finally:
        conn.close()


@router.patch("/housekeeping/{task_id}")
def update_housekeeping_task(
    task_id: int,
    payload: HousekeepingUpdateRequest,
    request: Request,
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    now = now_iso()
    conn = get_connection(db_path)
    try:
        task = conn.execute("SELECT * FROM housekeeping_tasks WHERE id = ?", (task_id,)).fetchone()
        if task is None:
            raise HTTPException(status_code=404, detail="Housekeeping task not found.")
        assert_owner_property_access(conn, user=user, hotel_code=str(task["hotel_code"]))

        assigned = sanitize_ugc(payload.assigned_to, 80) if payload.assigned_to is not None else task["assigned_to"]
        notes = sanitize_ugc(payload.notes, 300) if payload.notes is not None else task["notes"]
        completed_by = user.get("user_id") if payload.status == "completed" else task["completed_by"]
        inspected_by = user.get("user_id") if payload.status == "inspected" else task["inspected_by"]

        conn.execute(
            """
            UPDATE housekeeping_tasks
            SET status = ?, assigned_to = ?, notes = ?, completed_by = ?, inspected_by = ?, updated_at = ?
            WHERE id = ?
            """,
            (payload.status, assigned, notes, completed_by, inspected_by, now, task_id),
        )
        if payload.status == "completed":
            conn.execute(
                "UPDATE rooms SET room_condition = 'inspection_pending', updated_at = ? WHERE id = ?",
                (now, int(task["room_id"])),
            )
        elif payload.status == "inspected":
            conn.execute(
                "UPDATE rooms SET room_condition = 'clean_ready', updated_at = ? WHERE id = ?",
                (now, int(task["room_id"])),
            )
        conn.commit()
        updated = conn.execute("SELECT * FROM housekeeping_tasks WHERE id = ?", (task_id,)).fetchone()
        return {"status": "updated", "task": dict(updated)}
    finally:
        conn.close()


# ============================================================
# FOOD & DINING, PRICING, REVIEWS & REPORTS (Milestone 3.3E)
# ============================================================
class MealPlanUpsertRequest(BaseModel):
    hotel_code: str
    plan_code: Literal["RO", "BB", "HB", "FB", "AI"]
    plan_name: str = Field(min_length=2, max_length=80)
    breakfast_price_minor: int = Field(default=0, ge=0)
    lunch_price_minor: int = Field(default=0, ge=0)
    dinner_price_minor: int = Field(default=0, ge=0)
    currency: str = Field(default="INR", min_length=3, max_length=6)
    restaurant_hours: str = Field(default="07:00 - 23:00", max_length=80)
    room_service_available: bool = True
    is_active: bool = True


class DietaryUpsertRequest(BaseModel):
    hotel_code: str
    diet_type: Literal["vegetarian", "non_vegetarian", "vegan", "jain", "other"]
    label: str = Field(min_length=2, max_length=80)
    is_available: bool = True
    notes: str = Field(default="", max_length=200)


class RatePlanCreateRequest(BaseModel):
    hotel_code: str
    room_type_id: int | None = None
    name: str = Field(min_length=2, max_length=100)
    meal_plan_code: Literal["RO", "BB", "HB", "FB", "AI"] = "RO"
    refundable: bool = True
    cancel_deadline_hrs: int = Field(default=24, ge=0, le=336)
    payment_terms: Literal["pay_now", "pay_at_hotel"] = "pay_now"
    price_modifier_minor: int = 0
    tax_rate_bps: int = Field(default=1200, ge=0, le=3000)


class ReviewResponseRequest(BaseModel):
    response_text: str = Field(min_length=3, max_length=1000)


@router.get("/dining")
def get_owner_dining(
    request: Request,
    hotel_code: str | None = Query(default=None),
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        target = _resolve_target_hotel(conn, user, hotel_code)
        mps = conn.execute(
            "SELECT * FROM meal_plans WHERE hotel_code = ? ORDER BY plan_code", (target,)
        ).fetchall()
        diets = conn.execute(
            "SELECT * FROM dietary_options WHERE hotel_code = ? ORDER BY diet_type", (target,)
        ).fetchall()
        return {
            "hotel_code": target,
            "meal_plans": [dict(m) for m in mps],
            "dietary_options": [dict(d) for d in diets],
        }
    finally:
        conn.close()


@router.put("/dining/meal-plans")
def upsert_meal_plan(
    payload: MealPlanUpsertRequest,
    request: Request,
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        assert_owner_property_access(conn, user=user, hotel_code=payload.hotel_code)
        conn.execute(
            """
            INSERT INTO meal_plans (
                hotel_code, plan_code, plan_name,
                breakfast_price_minor, lunch_price_minor, dinner_price_minor,
                currency, restaurant_hours, room_service_available, is_active
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(hotel_code, plan_code) DO UPDATE SET
                plan_name = excluded.plan_name,
                breakfast_price_minor = excluded.breakfast_price_minor,
                lunch_price_minor = excluded.lunch_price_minor,
                dinner_price_minor = excluded.dinner_price_minor,
                currency = excluded.currency,
                restaurant_hours = excluded.restaurant_hours,
                room_service_available = excluded.room_service_available,
                is_active = excluded.is_active
            """,
            (
                payload.hotel_code,
                payload.plan_code,
                sanitize_ugc(payload.plan_name, 80),
                payload.breakfast_price_minor,
                payload.lunch_price_minor,
                payload.dinner_price_minor,
                payload.currency.upper(),
                sanitize_ugc(payload.restaurant_hours, 80),
                1 if payload.room_service_available else 0,
                1 if payload.is_active else 0,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM meal_plans WHERE hotel_code = ? AND plan_code = ?",
            (payload.hotel_code, payload.plan_code),
        ).fetchone()
        return {"status": "saved", "meal_plan": dict(row)}
    finally:
        conn.close()


@router.put("/dining/dietary")
def upsert_dietary_option(
    payload: DietaryUpsertRequest,
    request: Request,
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        assert_owner_property_access(conn, user=user, hotel_code=payload.hotel_code)
        conn.execute(
            """
            INSERT INTO dietary_options (hotel_code, diet_type, label, is_available, notes)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(hotel_code, diet_type) DO UPDATE SET
                label = excluded.label,
                is_available = excluded.is_available,
                notes = excluded.notes
            """,
            (
                payload.hotel_code,
                payload.diet_type,
                sanitize_ugc(payload.label, 80),
                1 if payload.is_available else 0,
                sanitize_ugc(payload.notes, 200),
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM dietary_options WHERE hotel_code = ? AND diet_type = ?",
            (payload.hotel_code, payload.diet_type),
        ).fetchone()
        return {"status": "saved", "dietary_option": dict(row)}
    finally:
        conn.close()


class ChildAgeBandPayload(BaseModel):
    min_age: int = Field(ge=0, le=17)
    max_age: int = Field(ge=0, le=17)
    charge_minor: int = Field(ge=0)
    label: str = Field(default="Child Band", max_length=60)


class OwnerPricingRulePayload(BaseModel):
    hotel_code: str
    category: str = Field(default="DEFAULT", min_length=2, max_length=40)
    included_adults: int = Field(default=2, ge=1, le=10)
    max_adults: int = Field(default=4, ge=1, le=12)
    max_children: int = Field(default=2, ge=0, le=8)
    max_occupancy: int = Field(default=5, ge=1, le=16)
    extra_adult_charge_minor: int = Field(default=120000, ge=0)
    complimentary_child_max_age: int = Field(default=5, ge=0, le=17)
    child_age_bands: list[ChildAgeBandPayload] = Field(default_factory=list)
    extra_bed_available: bool = True
    extra_bed_rate_minor: int = Field(default=90000, ge=0)
    tax_rate_bps: int = Field(default=1200, ge=0, le=3000)
    mandatory_fee_minor: int = Field(default=25000, ge=0)


@router.get("/pricing-rules")
def get_owner_pricing_rules(
    request: Request,
    hotel_code: str | None = Query(default=None),
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        target = _resolve_target_hotel(conn, user, hotel_code)
        rule = get_property_pricing_rule(conn, target, category="DEFAULT")
        all_rules = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM room_pricing_rules WHERE hotel_code = ? ORDER BY category",
                (target,),
            ).fetchall()
        ]
        return {"hotel_code": target, "active_rule": rule, "rules": all_rules}
    finally:
        conn.close()


@router.put("/pricing-rules")
def upsert_owner_pricing_rule(
    payload: OwnerPricingRulePayload,
    request: Request,
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    if payload.included_adults > payload.max_adults:
        raise HTTPException(status_code=422, detail="included_adults cannot exceed max_adults.")
    if payload.max_occupancy < payload.max_adults:
        raise HTTPException(status_code=422, detail="max_occupancy cannot be less than max_adults.")
    for b in payload.child_age_bands:
        if b.min_age > b.max_age:
            raise HTTPException(status_code=422, detail="Child age band min_age cannot exceed max_age.")

    db_path = ensure_pms_db(request)
    now = now_iso()
    bands_json = json.dumps(
        [b.model_dump() for b in payload.child_age_bands] if payload.child_age_bands else DEFAULT_CHILD_BANDS
    )
    conn = get_connection(db_path)
    try:
        assert_owner_property_access(conn, user=user, hotel_code=payload.hotel_code)
        conn.execute(
            """
            INSERT INTO room_pricing_rules (
                hotel_code, category, included_adults, max_adults, max_children, max_occupancy,
                extra_adult_charge_minor, complimentary_child_max_age, child_age_bands_json,
                extra_bed_available, extra_bed_rate_minor, tax_rate_bps, mandatory_fee_minor, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(hotel_code, category) DO UPDATE SET
                included_adults = excluded.included_adults,
                max_adults = excluded.max_adults,
                max_children = excluded.max_children,
                max_occupancy = excluded.max_occupancy,
                extra_adult_charge_minor = excluded.extra_adult_charge_minor,
                complimentary_child_max_age = excluded.complimentary_child_max_age,
                child_age_bands_json = excluded.child_age_bands_json,
                extra_bed_available = excluded.extra_bed_available,
                extra_bed_rate_minor = excluded.extra_bed_rate_minor,
                tax_rate_bps = excluded.tax_rate_bps,
                mandatory_fee_minor = excluded.mandatory_fee_minor,
                updated_at = excluded.updated_at
            """,
            (
                payload.hotel_code,
                sanitize_ugc(payload.category, 40),
                payload.included_adults,
                payload.max_adults,
                payload.max_children,
                payload.max_occupancy,
                payload.extra_adult_charge_minor,
                payload.complimentary_child_max_age,
                bands_json,
                1 if payload.extra_bed_available else 0,
                payload.extra_bed_rate_minor,
                payload.tax_rate_bps,
                payload.mandatory_fee_minor,
                now,
            ),
        )
        record_audit_log(
            conn,
            actor_user_id=user.get("user_id"),
            actor_role=user["primary_role"],
            action="OWNER_PRICING_RULE_UPDATED",
            resource_type="room_pricing_rule",
            resource_id=f"{payload.hotel_code}:{payload.category}",
            details={"included_adults": payload.included_adults, "extra_adult_charge_minor": payload.extra_adult_charge_minor},
        )
        conn.commit()
        return {"status": "saved", "rule": get_property_pricing_rule(conn, payload.hotel_code, payload.category)}
    finally:
        conn.close()


@router.get("/pricing")
def list_owner_rate_plans(
    request: Request,
    hotel_code: str | None = Query(default=None),
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        target = _resolve_target_hotel(conn, user, hotel_code)
        rps = conn.execute(
            """
            SELECT rp.*, rt.name AS room_type_name, rt.base_price_minor
            FROM rate_plans rp
            LEFT JOIN room_types rt ON rt.id = rp.room_type_id
            WHERE rp.hotel_code = ?
            ORDER BY rp.id DESC
            """,
            (target,),
        ).fetchall()
        rts = conn.execute(
            "SELECT * FROM room_types WHERE hotel_code = ? ORDER BY base_price_minor",
            (target,),
        ).fetchall()
        return {
            "hotel_code": target,
            "rate_plans": [dict(r) for r in rps],
            "room_types": [dict(t) for t in rts],
        }
    finally:
        conn.close()


@router.post("/pricing/rate-plans", status_code=201)
def create_rate_plan(
    payload: RatePlanCreateRequest,
    request: Request,
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    now = now_iso()
    conn = get_connection(db_path)
    try:
        assert_owner_property_access(conn, user=user, hotel_code=payload.hotel_code)
        cur = conn.execute(
            """
            INSERT INTO rate_plans (
                hotel_code, room_type_id, name, meal_plan_code, refundable,
                cancel_deadline_hrs, payment_terms, price_modifier_minor,
                tax_rate_bps, currency, is_active, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'INR', 1, ?)
            """,
            (
                payload.hotel_code,
                payload.room_type_id,
                sanitize_ugc(payload.name, 100),
                payload.meal_plan_code,
                1 if payload.refundable else 0,
                payload.cancel_deadline_hrs,
                payload.payment_terms,
                payload.price_modifier_minor,
                payload.tax_rate_bps,
                now,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM rate_plans WHERE id = ?", (int(cur.lastrowid),)).fetchone()
        return {"status": "created", "rate_plan": dict(row)}
    finally:
        conn.close()


@router.get("/reviews")
def list_owner_reviews(
    request: Request,
    hotel_code: str | None = Query(default=None),
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        target = _resolve_target_hotel(conn, user, hotel_code)
        rows = conn.execute(
            """
            SELECT gr.*, u.full_name AS guest_name, b.booking_ref,
                   rr.response_text, rr.created_at AS response_created_at
            FROM guest_reviews gr
            JOIN users u ON u.id = gr.user_id
            JOIN bookings b ON b.id = gr.booking_id
            LEFT JOIN review_responses rr ON rr.review_id = gr.id
            WHERE gr.hotel_code = ?
            ORDER BY gr.created_at DESC
            """,
            (target,),
        ).fetchall()
        return {"hotel_code": target, "reviews": [dict(r) for r in rows]}
    finally:
        conn.close()


@router.post("/reviews/{review_id}/respond")
def respond_to_guest_review(
    review_id: int,
    payload: ReviewResponseRequest,
    request: Request,
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    """Allow property owner to publish a response without ever editing guest ratings."""
    db_path = ensure_pms_db(request)
    now = now_iso()
    conn = get_connection(db_path)
    try:
        rev = conn.execute("SELECT * FROM guest_reviews WHERE id = ?", (review_id,)).fetchone()
        if rev is None:
            raise HTTPException(status_code=404, detail="Review not found.")
        assert_owner_property_access(conn, user=user, hotel_code=str(rev["hotel_code"]))
        if user.get("user_id") is None:
            raise HTTPException(status_code=403, detail="Authenticated owner session required.")

        clean_text = sanitize_ugc(payload.response_text, 1000)
        conn.execute(
            """
            INSERT INTO review_responses (review_id, hotel_code, owner_user_id, response_text, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(review_id) DO UPDATE SET
                response_text = excluded.response_text,
                updated_at = excluded.updated_at
            """,
            (review_id, str(rev["hotel_code"]), int(user["user_id"]), clean_text, now, now),
        )
        record_audit_log(
            conn,
            actor_user_id=int(user["user_id"]),
            actor_role=user["primary_role"],
            action="OWNER_REVIEW_RESPONSE",
            resource_type="guest_review",
            resource_id=str(review_id),
        )
        conn.commit()
        return {"status": "responded", "review_id": review_id, "response_text": clean_text}
    finally:
        conn.close()


@router.get("/reports")
def owner_reports(
    request: Request,
    hotel_code: str | None = Query(default=None),
    user: dict[str, Any] = Depends(_owner_dep),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    conn = get_connection(db_path)
    try:
        target = _resolve_target_hotel(conn, user, hotel_code)
        by_status = conn.execute(
            """
            SELECT status, COUNT(*) AS booking_count, COALESCE(SUM(total_minor), 0) AS total_minor
            FROM bookings WHERE hotel_code = ? GROUP BY status
            """,
            (target,),
        ).fetchall()
        by_meal = conn.execute(
            """
            SELECT meal_plan_code, COUNT(*) AS booking_count, COALESCE(SUM(meal_total_minor), 0) AS meal_minor
            FROM bookings WHERE hotel_code = ? GROUP BY meal_plan_code
            """,
            (target,),
        ).fetchall()
        maint_summary = conn.execute(
            """
            SELECT status, COUNT(*) AS count FROM maintenance_requests WHERE hotel_code = ? GROUP BY status
            """,
            (target,),
        ).fetchall()
        return {
            "hotel_code": target,
            "bookings_by_status": [dict(r) for r in by_status],
            "meal_plan_revenue": [dict(r) for r in by_meal],
            "maintenance_by_status": [dict(r) for r in maint_summary],
        }
    finally:
        conn.close()
