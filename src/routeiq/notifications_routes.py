"""Persistent User-Scoped Notification Centre API (Milestone 3.5D).

Enforces strict user ownership isolation, duplicate notification prevention via
`UNIQUE(user_id, dedup_key)`, notification preferences, and quiet hours.
"""

from __future__ import annotations

from datetime import datetime, timezone
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from routeiq.auth_routes import ensure_pms_db, require_session_user
from routeiq.db import get_connection
from routeiq.pms_service import create_notification_safe, now_iso, sanitize_ugc

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


class NotificationPreferencesRequest(BaseModel):
    booking_alerts: bool = True
    price_alerts: bool = True
    checkin_reminders: bool = True
    travel_alerts: bool = True
    owner_alerts: bool = True
    review_reminders: bool = True
    browser_push_enabled: bool = False
    quiet_hours_enabled: bool = False
    quiet_start: str = Field(default="22:00", pattern=r"^\d{2}:\d{2}$")
    quiet_end: str = Field(default="07:00", pattern=r"^\d{2}:\d{2}$")


@router.get("")
def get_notifications(
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    uid = int(user["user_id"])
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM notifications WHERE user_id = ? ORDER BY created_at DESC LIMIT 80",
            (uid,),
        ).fetchall()
        items = [dict(r) for r in rows]
        unread = sum(1 for x in items if not int(x["is_read"]))
        return {"count": len(items), "unread_count": unread, "notifications": items}
    finally:
        conn.close()


@router.post("/{notification_id}/read")
def mark_one_read(
    notification_id: int,
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    uid = int(user["user_id"])
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT id, user_id FROM notifications WHERE id = ?", (notification_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Notification not found.")
        if int(row["user_id"]) != uid:
            raise HTTPException(status_code=403, detail="Cannot modify another user's notification.")
        conn.execute("UPDATE notifications SET is_read = 1 WHERE id = ?", (notification_id,))
        conn.commit()
        return {"status": "ok", "notification_id": notification_id}
    finally:
        conn.close()


@router.post("/read-all")
def mark_all_read(
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    uid = int(user["user_id"])
    conn = get_connection(db_path)
    try:
        cur = conn.execute(
            "UPDATE notifications SET is_read = 1 WHERE user_id = ? AND is_read = 0",
            (uid,),
        )
        conn.commit()
        return {"status": "ok", "updated": cur.rowcount}
    finally:
        conn.close()


@router.get("/preferences")
def get_preferences(
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    uid = int(user["user_id"])
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM notification_preferences WHERE user_id = ?", (uid,)
        ).fetchone()
        if row is None:
            return {
                "preferences": {
                    "user_id": uid,
                    "booking_alerts": True,
                    "price_alerts": True,
                    "checkin_reminders": True,
                    "travel_alerts": True,
                    "owner_alerts": True,
                    "review_reminders": True,
                    "browser_push_enabled": False,
                    "quiet_hours_enabled": False,
                    "quiet_start": "22:00",
                    "quiet_end": "07:00",
                }
            }
        d = dict(row)
        for k in (
            "booking_alerts", "price_alerts", "checkin_reminders",
            "travel_alerts", "owner_alerts", "review_reminders",
            "browser_push_enabled", "quiet_hours_enabled",
        ):
            d[k] = bool(d[k])
        return {"preferences": d}
    finally:
        conn.close()


@router.put("/preferences")
def update_preferences(
    payload: NotificationPreferencesRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_session_user),
) -> dict[str, Any]:
    db_path = ensure_pms_db(request)
    uid = int(user["user_id"])
    now = now_iso()
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT INTO notification_preferences (
                user_id, booking_alerts, price_alerts, checkin_reminders,
                travel_alerts, owner_alerts, review_reminders,
                browser_push_enabled, quiet_hours_enabled, quiet_start, quiet_end, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                booking_alerts = excluded.booking_alerts,
                price_alerts = excluded.price_alerts,
                checkin_reminders = excluded.checkin_reminders,
                travel_alerts = excluded.travel_alerts,
                owner_alerts = excluded.owner_alerts,
                review_reminders = excluded.review_reminders,
                browser_push_enabled = excluded.browser_push_enabled,
                quiet_hours_enabled = excluded.quiet_hours_enabled,
                quiet_start = excluded.quiet_start,
                quiet_end = excluded.quiet_end,
                updated_at = excluded.updated_at
            """,
            (
                uid,
                1 if payload.booking_alerts else 0,
                1 if payload.price_alerts else 0,
                1 if payload.checkin_reminders else 0,
                1 if payload.travel_alerts else 0,
                1 if payload.owner_alerts else 0,
                1 if payload.review_reminders else 0,
                1 if payload.browser_push_enabled else 0,
                1 if payload.quiet_hours_enabled else 0,
                payload.quiet_start,
                payload.quiet_end,
                now,
            ),
        )
        conn.commit()
        return {"status": "saved", "preferences": payload.model_dump()}
    finally:
        conn.close()
