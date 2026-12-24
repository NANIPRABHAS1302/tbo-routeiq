"""Transactional Property Management Service (PMS) domain logic.

Covers:
- Minor-unit (paise/cents) server-side pricing with room rate + meal plan + taxes + fees
- Transactional room allocation (`BEGIN IMMEDIATE`) with check-in inclusive / checkout exclusive overlap checks
- Concurrent double-booking prevention and maintenance block conflict protection
- Explicit inventory mapping guard (never allocates physical room for unmapped external supplier bookings)
- Post-checkout housekeeping workflow and sanitized verified guest reviews
"""

from __future__ import annotations

from datetime import date, datetime, timezone
import html
import json
import re
import sqlite3
from typing import Any
import uuid

from fastapi import HTTPException

from routeiq.pricing import (
    RoomOccupancySpec,
    calculate_occupancy_pricing,
    distribute_guests_across_rooms,
)
from routeiq.session_auth import record_audit_log

_NOTIF_PREF_MAP: dict[str, str] = {
    "booking": "booking_alerts",
    "booking_cancelled": "booking_alerts",
    "price_consent": "price_alerts",
    "checkin_reminder": "checkin_reminders",
    "checkout_reminder": "checkin_reminders",
    "travel": "travel_alerts",
    "owner_booking": "owner_alerts",
    "maintenance": "owner_alerts",
    "review_reminder": "review_reminders",
}


def _in_quiet_hours(quiet_start: str, quiet_end: str, now_dt: datetime | None = None) -> bool:
    try:
        sh, sm = [int(x) for x in quiet_start.split(":")]
        eh, em = [int(x) for x in quiet_end.split(":")]
    except Exception:
        return False
    dt = now_dt or datetime.now()
    cur_m = dt.hour * 60 + dt.minute
    start_m = sh * 60 + sm
    end_m = eh * 60 + em
    if start_m <= end_m:
        return start_m <= cur_m < end_m
    return cur_m >= start_m or cur_m < end_m


def create_notification_safe(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    category: str,
    title: str,
    message: str,
    dedup_key: str | None = None,
    respect_preferences: bool = True,
) -> dict[str, Any]:
    """Insert a user-scoped notification safely, enforcing preferences, quiet hours, and deduplication."""
    if respect_preferences:
        pref = conn.execute(
            "SELECT * FROM notification_preferences WHERE user_id = ?", (user_id,)
        ).fetchone()
        if pref is not None:
            col = _NOTIF_PREF_MAP.get(category)
            if col and int(pref[col]) == 0:
                return {"delivered": False, "reason": "disabled_by_preference"}
            if int(pref["quiet_hours_enabled"]) == 1 and category not in {"booking", "price_consent"}:
                if _in_quiet_hours(str(pref["quiet_start"]), str(pref["quiet_end"])):
                    return {"delivered": False, "reason": "suppressed_quiet_hours"}

    if dedup_key:
        existing = conn.execute(
            "SELECT id FROM notifications WHERE user_id = ? AND dedup_key = ?",
            (user_id, dedup_key),
        ).fetchone()
        if existing is not None:
            return {"delivered": False, "duplicate": True, "notification_id": int(existing["id"])}

    cur = conn.execute(
        """
        INSERT INTO notifications (user_id, category, title, message, is_read, dedup_key, created_at)
        VALUES (?, ?, ?, ?, 0, ?, ?)
        """,
        (
            user_id,
            sanitize_ugc(category, 40),
            sanitize_ugc(title, 140),
            sanitize_ugc(message, 500),
            dedup_key,
            now_iso(),
        ),
    )
    return {"delivered": True, "duplicate": False, "notification_id": int(cur.lastrowid)}

_TAG_RE = re.compile(r"<[^>]+>")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sanitize_ugc(text: str | None, max_len: int = 1200) -> str:
    """Strip HTML tags and escape special characters in user-generated content."""
    if not text:
        return ""
    stripped = _TAG_RE.sub("", str(text)).strip()
    escaped = html.escape(stripped, quote=True)
    return escaped[:max_len]


def validate_date_range(check_in: str, check_out: str) -> tuple[date, date, int]:
    try:
        d1 = date.fromisoformat(check_in)
        d2 = date.fromisoformat(check_out)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Dates must be valid ISO YYYY-MM-DD strings.") from exc
    nights = (d2 - d1).days
    if nights <= 0:
        raise HTTPException(status_code=422, detail="check_out must be strictly after check_in.")
    return d1, d2, nights


def compute_server_booking_price(
    conn: sqlite3.Connection,
    *,
    hotel_code: str,
    room_base_price_minor: int,
    nights: int,
    adults: int,
    children: int,
    rooms_count: int,
    meal_plan_code: str,
    tax_rate_bps: int = 1200,
    service_fee_minor: int = 25000,
) -> dict[str, int | str]:
    """Calculate booking breakdown strictly server-side in minor units (e.g., INR paise)."""
    room_subtotal_minor = int(room_base_price_minor) * nights * rooms_count

    mp = conn.execute(
        """
        SELECT breakfast_price_minor, lunch_price_minor, dinner_price_minor, currency
        FROM meal_plans
        WHERE hotel_code = ? AND plan_code = ? AND is_active = 1
        """,
        (hotel_code, meal_plan_code),
    ).fetchone()

    per_guest_night_meal = 0
    currency = "INR"
    if mp is not None:
        currency = str(mp["currency"] or "INR")
        if meal_plan_code == "BB":
            per_guest_night_meal = int(mp["breakfast_price_minor"])
        elif meal_plan_code == "HB":
            per_guest_night_meal = int(mp["breakfast_price_minor"]) + int(mp["dinner_price_minor"])
        elif meal_plan_code == "FB":
            per_guest_night_meal = (
                int(mp["breakfast_price_minor"])
                + int(mp["lunch_price_minor"])
                + int(mp["dinner_price_minor"])
            )
        elif meal_plan_code == "AI":
            per_guest_night_meal = (
                int(mp["breakfast_price_minor"])
                + int(mp["lunch_price_minor"])
                + int(mp["dinner_price_minor"])
            )
    else:
        # Standard deterministic fallback meal tariff only if owner hasn't configured explicit meal_plans row
        fallback_map = {"RO": 0, "BB": 40000, "HB": 110000, "FB": 165000, "AI": 220000}
        per_guest_night_meal = fallback_map.get(meal_plan_code, 0)

    # Children count as 0.5 meal guest (rounded integer minor units)
    effective_meal_guests = adults + (children * 0.5)
    meal_total_minor = int(round(per_guest_night_meal * effective_meal_guests * nights))
    taxable = room_subtotal_minor + meal_total_minor
    tax_minor = int(round((taxable * tax_rate_bps) / 10000.0))
    fees_minor = int(service_fee_minor) * rooms_count
    total_minor = room_subtotal_minor + meal_total_minor + tax_minor + fees_minor

    return {
        "room_subtotal_minor": room_subtotal_minor,
        "meal_total_minor": meal_total_minor,
        "tax_minor": tax_minor,
        "fees_minor": fees_minor,
        "total_minor": total_minor,
        "currency": currency,
    }


def is_room_eligible_for_dates(
    conn: sqlite3.Connection,
    *,
    room: sqlite3.Row,
    check_in: str,
    check_out: str,
    adults: int,
    children: int,
    category: str | None = None,
    requires_ac: bool | None = None,
    require_clean_ready: bool = True,
    exclude_booking_id: int | None = None,
) -> tuple[bool, str]:
    """Validate physical room eligibility and half-open [check_in, check_out) availability."""
    if not int(room["is_active"]):
        return False, "Room is deactivated."
    if room["room_condition"] == "out_of_service":
        return False, "Room is out of service."
    if require_clean_ready and room["room_condition"] != "clean_ready":
        return False, f"Room housekeeping status is '{room['room_condition']}' (not clean_ready)."
    if category and str(room["category"]).lower() != category.lower():
        return False, f"Room category '{room['category']}' does not match '{category}'."
    if requires_ac is True and room["ac_type"] != "ac":
        return False, "Room is Non-AC but AC was requested."
    if requires_ac is False and room["ac_type"] != "non_ac":
        return False, "Room is AC but Non-AC was requested."
    if adults > int(room["max_adults"]):
        return False, "Adults exceed room max_adults."
    if children > int(room["max_children"]):
        return False, "Children exceed room max_children."
    if (adults + children) > int(room["max_occupancy"]):
        return False, "Total guests exceed room max_occupancy."

    room_id = int(room["id"])

    # Overlap rule: check_in inclusive, check_out exclusive -> existing.check_in < new_out AND existing.check_out > new_in
    overlap_sql = """
        SELECT id, booking_id FROM room_allocations
        WHERE room_id = ?
          AND status IN ('active', 'checked_in')
          AND check_in < ?
          AND check_out > ?
    """
    params: list[Any] = [room_id, check_out, check_in]
    if exclude_booking_id is not None:
        overlap_sql += " AND booking_id != ?"
        params.append(exclude_booking_id)

    conflict = conn.execute(overlap_sql, params).fetchone()
    if conflict is not None:
        return False, f"Room overlaps existing confirmed allocation #{conflict['id']}."

    block = conn.execute(
        """
        SELECT id, reason FROM room_blocks
        WHERE room_id = ?
          AND status = 'active'
          AND start_date < ?
          AND end_date > ?
        """,
        (room_id, check_out, check_in),
    ).fetchone()
    if block is not None:
        return False, f"Room is blocked for maintenance: {block['reason']}."

    return True, "eligible"


def allocate_room_transactional(
    conn: sqlite3.Connection,
    *,
    booking_id: int,
    hotel_code: str,
    check_in: str,
    check_out: str,
    adults: int,
    children: int,
    category: str | None = None,
    requires_ac: bool | None = None,
    specific_room_id: int | None = None,
    allocated_by: int | None = None,
    allocation_mode: str = "auto",
    require_clean_ready: bool = True,
    manage_transaction: bool = True,
) -> dict[str, Any]:
    """Atomically allocate a physical room using SQLite BEGIN IMMEDIATE to prevent race double-bookings."""
    validate_date_range(check_in, check_out)
    now = now_iso()

    if manage_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        bk = conn.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
        if bk is None:
            raise HTTPException(status_code=404, detail="Booking not found.")
        if bk["hotel_code"] != hotel_code:
            raise HTTPException(status_code=403, detail="Booking does not belong to this property.")
        if bk["source_type"] == "external_supplier" and not int(bk["inventory_mapped"]):
            raise HTTPException(
                status_code=409,
                detail="Cannot allocate a physical room to an external supplier reservation without an explicit inventory mapping.",
            )
        if bk["status"] in ("cancelled", "no_show", "checked_out", "pending_reconciliation"):
            raise HTTPException(
                status_code=409,
                detail=f"Cannot allocate a room for booking in status '{bk['status']}'.",
            )

        chosen_room: sqlite3.Row | None = None
        last_reason = "No matching rooms available for the requested dates."

        if specific_room_id is not None:
            room = conn.execute(
                "SELECT * FROM rooms WHERE id = ? AND hotel_code = ?",
                (specific_room_id, hotel_code),
            ).fetchone()
            if room is None:
                raise HTTPException(status_code=404, detail="Specified room not found in this property.")
            ok, reason = is_room_eligible_for_dates(
                conn,
                room=room,
                check_in=check_in,
                check_out=check_out,
                adults=adults,
                children=children,
                category=category,
                requires_ac=requires_ac,
                require_clean_ready=require_clean_ready,
                exclude_booking_id=booking_id,
            )
            if not ok:
                raise HTTPException(status_code=409, detail=reason)
            chosen_room = room
        else:
            candidates = conn.execute(
                """
                SELECT * FROM rooms
                WHERE hotel_code = ? AND is_active = 1
                ORDER BY floor ASC, room_number ASC
                """,
                (hotel_code,),
            ).fetchall()
            for cand in candidates:
                ok, reason = is_room_eligible_for_dates(
                    conn,
                    room=cand,
                    check_in=check_in,
                    check_out=check_out,
                    adults=adults,
                    children=children,
                    category=category,
                    requires_ac=requires_ac,
                    require_clean_ready=require_clean_ready,
                    exclude_booking_id=booking_id,
                )
                if ok:
                    chosen_room = cand
                    break
                last_reason = reason

        if chosen_room is None:
            raise HTTPException(status_code=409, detail=last_reason)

        # Release any prior active allocation for this booking before re-allocating
        conn.execute(
            """
            UPDATE room_allocations SET status = 'released', updated_at = ?
            WHERE booking_id = ? AND status = 'active'
            """,
            (now, booking_id),
        )

        cur = conn.execute(
            """
            INSERT INTO room_allocations (
                booking_id, room_id, hotel_code, check_in, check_out,
                allocation_mode, allocated_by, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
            """,
            (
                booking_id,
                int(chosen_room["id"]),
                hotel_code,
                check_in,
                check_out,
                allocation_mode,
                allocated_by,
                now,
                now,
            ),
        )
        alloc_id = int(cur.lastrowid)

        # Update booking_rooms link if present
        br = conn.execute(
            "SELECT id FROM booking_rooms WHERE booking_id = ? ORDER BY id ASC LIMIT 1",
            (booking_id,),
        ).fetchone()
        if br is not None:
            conn.execute(
                "UPDATE booking_rooms SET room_id = ?, status = 'allocated' WHERE id = ?",
                (int(chosen_room["id"]), int(br["id"])),
            )
        else:
            conn.execute(
                """
                INSERT INTO booking_rooms (
                    booking_id, room_id, room_type_id, requested_category,
                    requires_ac, adults, children, nightly_rate_minor, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'allocated', ?)
                """,
                (
                    booking_id,
                    int(chosen_room["id"]),
                    chosen_room["room_type_id"],
                    chosen_room["category"],
                    1 if chosen_room["ac_type"] == "ac" else 0,
                    adults,
                    children,
                    int(chosen_room["base_price_minor"]),
                    now,
                ),
            )

        record_audit_log(
            conn,
            actor_user_id=allocated_by,
            actor_role="hotel_owner" if allocated_by else "system",
            action="ROOM_ALLOCATED",
            resource_type="room_allocation",
            resource_id=str(alloc_id),
            correlation_id=str(bk["correlation_id"]),
            details={
                "booking_id": booking_id,
                "room_id": int(chosen_room["id"]),
                "room_number": chosen_room["room_number"],
                "mode": allocation_mode,
            },
        )
        if manage_transaction:
            conn.commit()
        return {
            "allocation_id": alloc_id,
            "booking_id": booking_id,
            "room_id": int(chosen_room["id"]),
            "room_number": chosen_room["room_number"],
            "category": chosen_room["category"],
            "ac_type": chosen_room["ac_type"],
            "check_in": check_in,
            "check_out": check_out,
            "allocation_mode": allocation_mode,
            "status": "active",
        }
    except Exception:
        if manage_transaction:
            conn.rollback()
        raise


def create_inventory_booking_transactional(
    conn: sqlite3.Connection,
    *,
    idempotency_key: str,
    hotel_code: str,
    user_id: int | None,
    guest_name: str,
    guest_email: str,
    check_in: str,
    check_out: str,
    adults: int,
    children: int,
    children_ages: list[int] | None = None,
    rooms_count: int = 1,
    room_guests: list[RoomOccupancySpec] | None = None,
    category: str | None = None,
    requires_ac: bool | None = None,
    specific_room_id: int | None = None,
    meal_plan_code: str = "RO",
    dietary_preference: str = "none",
    extra_beds: int = 0,
    selected_extras: list[str] | None = None,
    expected_total_minor: int | None = None,
    price_change_consent: bool = False,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Create a direct-inventory booking atomically with idempotency, occupancy+meal pricing, price-delta consent & multi-room allocation."""
    _, _, nights = validate_date_range(check_in, check_out)
    ages = list(children_ages) if children_ages is not None else ([8] * max(0, children))
    effective_children = len(ages)
    distribution = distribute_guests_across_rooms(adults, ages, rooms_count, room_guests)
    corr_id = correlation_id or f"corr-bk-{uuid.uuid4().hex[:10]}"
    now = now_iso()

    conn.execute("BEGIN IMMEDIATE")
    try:
        # Strict idempotency replay check
        existing = conn.execute(
            "SELECT * FROM bookings WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if existing is not None:
            allocs = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT ra.*, r.room_number FROM room_allocations ra
                    JOIN rooms r ON r.id = ra.room_id
                    WHERE ra.booking_id = ? AND ra.status IN ('active', 'checked_in', 'checked_out')
                    ORDER BY ra.id ASC
                    """,
                    (int(existing["id"]),),
                ).fetchall()
            ]
            conn.commit()
            return {
                "status": "DUPLICATE_REPLAY",
                "idempotent_replay": True,
                "booking": dict(existing),
                "allocation": allocs[0] if allocs else None,
                "allocations": allocs,
            }

        # Find `rooms_count` distinct eligible physical rooms atomically
        if specific_room_id is not None and rooms_count == 1:
            candidates = conn.execute(
                "SELECT * FROM rooms WHERE id = ? AND hotel_code = ?",
                (specific_room_id, hotel_code),
            ).fetchall()
        else:
            candidates = conn.execute(
                """
                SELECT * FROM rooms
                WHERE hotel_code = ? AND is_active = 1
                ORDER BY CASE WHEN id = ? THEN 0 ELSE 1 END, base_price_minor ASC, floor ASC, room_number ASC
                """,
                (hotel_code, specific_room_id or -1),
            ).fetchall()

        chosen_rooms: list[sqlite3.Row] = []
        used_room_ids: set[int] = set()
        last_err = "No eligible rooms available for the selected dates and preferences."
        for rg in distribution:
            rg_adults = int(rg["adults"])
            rg_children = len(rg["children_ages"])
            found: sqlite3.Row | None = None
            for cand in candidates:
                if int(cand["id"]) in used_room_ids:
                    continue
                ok, reason = is_room_eligible_for_dates(
                    conn,
                    room=cand,
                    check_in=check_in,
                    check_out=check_out,
                    adults=rg_adults,
                    children=rg_children,
                    category=category,
                    requires_ac=requires_ac,
                    require_clean_ready=True,
                )
                if ok:
                    found = cand
                    break
                last_err = reason
            if found is None:
                conn.rollback()
                raise HTTPException(status_code=409, detail=last_err)
            chosen_rooms.append(found)
            used_room_ids.add(int(found["id"]))

        avg_base_minor = int(round(sum(int(r["base_price_minor"]) for r in chosen_rooms) / len(chosen_rooms)))
        pricing = calculate_occupancy_pricing(
            conn,
            hotel_code=hotel_code,
            base_nightly_minor=avg_base_minor,
            check_in=check_in,
            check_out=check_out,
            adults=adults,
            children_ages=ages,
            rooms_count=rooms_count,
            room_guests=room_guests,
            category=str(chosen_rooms[0]["category"]),
            meal_plan_code=meal_plan_code,
            extra_beds=extra_beds,
            selected_extras=selected_extras,
            validate_capacity=True,
        )
        live_total_minor = int(pricing["total_minor"])
        price_delta_minor = 0
        if expected_total_minor is not None and live_total_minor != int(expected_total_minor):
            price_delta_minor = live_total_minor - int(expected_total_minor)
            if not price_change_consent:
                if user_id is not None:
                    create_notification_safe(
                        conn,
                        user_id=user_id,
                        category="price_consent",
                        title="Revised Price Confirmation Required",
                        message=f"Revalidated total changed by ₹{price_delta_minor / 100:.0f}. Review and confirm before booking.",
                        dedup_key=f"price_consent:{idempotency_key}",
                    )
                    conn.commit()
                else:
                    conn.rollback()
                return {
                    "status": "PRICE_CHANGED_CONFIRM_REQUIRED",
                    "idempotent_replay": False,
                    "expected_total_minor": int(expected_total_minor),
                    "live_total_minor": live_total_minor,
                    "price_delta_minor": price_delta_minor,
                    "pricing": pricing,
                    "message": "Revalidated total changed. Explicit confirmation is required before booking.",
                }

        booking_ref = f"RIQ-{uuid.uuid4().hex[:8].upper()}"
        cur = conn.execute(
            """
            INSERT INTO bookings (
                booking_ref, idempotency_key, correlation_id, user_id, hotel_code,
                source_type, inventory_mapped, supplier_id, guest_name, guest_email,
                check_in, check_out, adults, children, rooms_count,
                meal_plan_code, dietary_preference,
                room_subtotal_minor, extra_adult_minor, child_charges_minor,
                meal_total_minor, extras_minor, tax_minor, fees_minor, total_minor,
                children_ages_json, room_guests_json,
                currency, status, price_delta_minor, revalidated_at, is_synthetic,
                created_at, updated_at
            ) VALUES (
                ?, ?, ?, ?, ?,
                'direct_inventory', 1, 'DIRECT', ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?,
                ?, 'confirmed', ?, ?, 1,
                ?, ?
            )
            """,
            (
                booking_ref,
                idempotency_key,
                corr_id,
                user_id,
                hotel_code,
                sanitize_ugc(guest_name, 120),
                guest_email.strip(),
                check_in,
                check_out,
                adults,
                effective_children,
                rooms_count,
                meal_plan_code,
                dietary_preference,
                int(pricing["room_subtotal_minor"]),
                int(pricing["extra_adult_minor"]),
                int(pricing["child_charges_minor"]),
                int(pricing["meal_total_minor"]),
                int(pricing["extras_minor"]),
                int(pricing["tax_minor"]),
                int(pricing["fees_minor"]),
                live_total_minor,
                json.dumps(ages),
                json.dumps(distribution),
                str(pricing["currency"]),
                price_delta_minor,
                now,
                now,
                now,
            ),
        )
        booking_id = int(cur.lastrowid)

        allocations: list[dict[str, Any]] = []
        for idx, (room_row, rg) in enumerate(zip(chosen_rooms, distribution)):
            # Insert each room's allocation directly inside the active BEGIN IMMEDIATE transaction
            acur = conn.execute(
                """
                INSERT INTO room_allocations (
                    booking_id, room_id, hotel_code, check_in, check_out,
                    allocation_mode, allocated_by, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                """,
                (
                    booking_id,
                    int(room_row["id"]),
                    hotel_code,
                    check_in,
                    check_out,
                    "manual" if (specific_room_id is not None and idx == 0) else "auto",
                    user_id,
                    now,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO booking_rooms (
                    booking_id, room_id, room_type_id, requested_category,
                    requires_ac, adults, children, nightly_rate_minor, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'allocated', ?)
                """,
                (
                    booking_id,
                    int(room_row["id"]),
                    room_row["room_type_id"],
                    room_row["category"],
                    1 if room_row["ac_type"] == "ac" else 0,
                    int(rg["adults"]),
                    len(rg["children_ages"]),
                    int(room_row["base_price_minor"]),
                    now,
                ),
            )
            allocations.append(
                {
                    "allocation_id": int(acur.lastrowid),
                    "booking_id": booking_id,
                    "room_id": int(room_row["id"]),
                    "room_number": room_row["room_number"],
                    "category": room_row["category"],
                    "ac_type": room_row["ac_type"],
                    "check_in": check_in,
                    "check_out": check_out,
                    "status": "active",
                }
            )

        room_nums_label = ", ".join(a["room_number"] for a in allocations)
        if user_id is not None:
            create_notification_safe(
                conn,
                user_id=user_id,
                category="booking",
                title=f"Booking Confirmed: {booking_ref}",
                message=f"Room(s) {room_nums_label} allocated for {check_in} to {check_out} ({meal_plan_code}).",
                dedup_key=f"bk_confirm:{booking_ref}",
            )

        # Notify approved property owners about the new booking
        owners = conn.execute(
            "SELECT user_id FROM hotel_owners WHERE hotel_code = ? AND approval_status = 'approved'",
            (hotel_code,),
        ).fetchall()
        for own in owners:
            create_notification_safe(
                conn,
                user_id=int(own["user_id"]),
                category="owner_booking",
                title=f"New Booking: {booking_ref}",
                message=f"{sanitize_ugc(guest_name, 80)} booked Room(s) {room_nums_label} ({check_in} to {check_out}).",
                dedup_key=f"owner_bk:{booking_ref}",
            )

        record_audit_log(
            conn,
            actor_user_id=user_id,
            actor_role="guest" if user_id else "api",
            action="BOOKING_CONFIRMED",
            resource_type="booking",
            resource_id=booking_ref,
            correlation_id=corr_id,
            details={"hotel_code": hotel_code, "total_minor": live_total_minor, "rooms": room_nums_label},
        )

        bk_row = conn.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
        conn.commit()
        return {
            "status": "CONFIRMED",
            "idempotent_replay": False,
            "booking": dict(bk_row),
            "allocation": allocations[0],
            "allocations": allocations,
            "pricing": pricing,
        }
    except Exception:
        conn.rollback()
        raise
