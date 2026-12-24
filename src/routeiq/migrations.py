"""Additive, idempotent SQLite migrations for Phase 3.3 Property Management & Auth.

Reuses the existing `hotels` table (preserving all 70 seeded HTL_* and curated KGL_* rows),
enforces foreign keys (`PRAGMA foreign_keys = ON`), creates all 21 required relational tables
plus indexes and uniqueness constraints, and seeds synthetic demo accounts/inventory ONLY on
synthetic `HTL_*` properties (never claiming ownership of real-world Kaggle properties).
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from typing import Any

from routeiq.db import DEFAULT_DB_PATH, get_connection, init_db
from routeiq.session_auth import hash_password
from routeiq.sightseeing_seed import ensure_phase3_6_tables_and_seed

ALL_ROLES: tuple[tuple[str, str], ...] = (
    ("guest", "Registered hotel guest / customer"),
    ("travel_agent", "Approved B2B travel agent"),
    ("hotel_owner", "Approved property owner / operator"),
    ("admin", "Platform administrator"),
    ("executive", "Read-only business analytics executive"),
)

SCHEMA_STATEMENTS: tuple[str, ...] = (
    # 1. users
    """
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT NOT NULL UNIQUE COLLATE NOCASE,
        full_name TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        account_status TEXT NOT NULL DEFAULT 'active'
            CHECK (account_status IN ('active', 'pending_approval', 'suspended', 'rejected')),
        phone TEXT NOT NULL DEFAULT '',
        is_synthetic INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    # 2. roles
    """
    CREATE TABLE IF NOT EXISTS roles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        description TEXT NOT NULL DEFAULT ''
    )
    """,
    # 3. user_roles
    """
    CREATE TABLE IF NOT EXISTS user_roles (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        role_id INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
        assigned_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        assigned_at TEXT NOT NULL,
        PRIMARY KEY (user_id, role_id)
    )
    """,
    # 4. sessions
    """
    CREATE TABLE IF NOT EXISTS sessions (
        session_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        csrf_token TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        revoked_at TEXT,
        user_agent TEXT NOT NULL DEFAULT '',
        ip_address TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at)",
    # 5. hotel_owners (property-level ownership isolation)
    """
    CREATE TABLE IF NOT EXISTS hotel_owners (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        hotel_code TEXT NOT NULL REFERENCES hotels(hotel_code) ON DELETE CASCADE,
        approval_status TEXT NOT NULL DEFAULT 'pending'
            CHECK (approval_status IN ('pending', 'approved', 'revoked')),
        approved_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        is_synthetic INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        UNIQUE (user_id, hotel_code)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hotel_owners_user ON hotel_owners(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_hotel_owners_hotel ON hotel_owners(hotel_code)",
    # 6. room_types
    """
    CREATE TABLE IF NOT EXISTS room_types (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        hotel_code TEXT NOT NULL REFERENCES hotels(hotel_code) ON DELETE CASCADE,
        name TEXT NOT NULL,
        category TEXT NOT NULL,
        ac_type TEXT NOT NULL DEFAULT 'ac' CHECK (ac_type IN ('ac', 'non_ac')),
        bed_type TEXT NOT NULL DEFAULT 'king',
        max_adults INTEGER NOT NULL DEFAULT 2 CHECK (max_adults >= 1),
        max_children INTEGER NOT NULL DEFAULT 1 CHECK (max_children >= 0),
        max_occupancy INTEGER NOT NULL DEFAULT 3 CHECK (max_occupancy >= 1),
        base_price_minor INTEGER NOT NULL DEFAULT 450000 CHECK (base_price_minor >= 0),
        currency TEXT NOT NULL DEFAULT 'INR',
        description TEXT NOT NULL DEFAULT '',
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        UNIQUE (hotel_code, name)
    )
    """,
    # 7. rooms
    """
    CREATE TABLE IF NOT EXISTS rooms (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        hotel_code TEXT NOT NULL REFERENCES hotels(hotel_code) ON DELETE CASCADE,
        room_type_id INTEGER REFERENCES room_types(id) ON DELETE SET NULL,
        room_number TEXT NOT NULL,
        floor INTEGER NOT NULL DEFAULT 1,
        category TEXT NOT NULL,
        ac_type TEXT NOT NULL DEFAULT 'ac' CHECK (ac_type IN ('ac', 'non_ac')),
        bed_type TEXT NOT NULL DEFAULT 'king',
        max_adults INTEGER NOT NULL DEFAULT 2 CHECK (max_adults >= 1),
        max_children INTEGER NOT NULL DEFAULT 1 CHECK (max_children >= 0),
        max_occupancy INTEGER NOT NULL DEFAULT 3 CHECK (max_occupancy >= 1),
        base_price_minor INTEGER NOT NULL DEFAULT 450000 CHECK (base_price_minor >= 0),
        currency TEXT NOT NULL DEFAULT 'INR',
        wifi INTEGER NOT NULL DEFAULT 1,
        television INTEGER NOT NULL DEFAULT 1,
        bathroom_type TEXT NOT NULL DEFAULT 'attached_rain_shower',
        accessible INTEGER NOT NULL DEFAULT 0,
        balcony INTEGER NOT NULL DEFAULT 0,
        smoking_policy TEXT NOT NULL DEFAULT 'non_smoking'
            CHECK (smoking_policy IN ('non_smoking', 'smoking')),
        room_service INTEGER NOT NULL DEFAULT 1,
        room_condition TEXT NOT NULL DEFAULT 'clean_ready'
            CHECK (room_condition IN ('clean_ready', 'needs_cleaning', 'inspection_pending', 'out_of_service')),
        image_url TEXT NOT NULL DEFAULT '/static/img/hotel-room.svg',
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE (hotel_code, room_number)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_rooms_hotel ON rooms(hotel_code, is_active)",
    # 8. room_amenities
    """
    CREATE TABLE IF NOT EXISTS room_amenities (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_id INTEGER NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
        amenity_key TEXT NOT NULL,
        amenity_label TEXT NOT NULL,
        available INTEGER NOT NULL DEFAULT 1,
        UNIQUE (room_id, amenity_key)
    )
    """,
    # 9. rate_plans
    """
    CREATE TABLE IF NOT EXISTS rate_plans (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        hotel_code TEXT NOT NULL REFERENCES hotels(hotel_code) ON DELETE CASCADE,
        room_type_id INTEGER REFERENCES room_types(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        meal_plan_code TEXT NOT NULL DEFAULT 'RO'
            CHECK (meal_plan_code IN ('RO', 'BB', 'HB', 'FB', 'AI')),
        refundable INTEGER NOT NULL DEFAULT 1,
        cancel_deadline_hrs INTEGER NOT NULL DEFAULT 24 CHECK (cancel_deadline_hrs >= 0),
        payment_terms TEXT NOT NULL DEFAULT 'pay_now'
            CHECK (payment_terms IN ('pay_now', 'pay_at_hotel')),
        price_modifier_minor INTEGER NOT NULL DEFAULT 0,
        tax_rate_bps INTEGER NOT NULL DEFAULT 1200 CHECK (tax_rate_bps >= 0),
        currency TEXT NOT NULL DEFAULT 'INR',
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    )
    """,
    # 10. meal_plans
    """
    CREATE TABLE IF NOT EXISTS meal_plans (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        hotel_code TEXT NOT NULL REFERENCES hotels(hotel_code) ON DELETE CASCADE,
        plan_code TEXT NOT NULL CHECK (plan_code IN ('RO', 'BB', 'HB', 'FB', 'AI')),
        plan_name TEXT NOT NULL,
        breakfast_price_minor INTEGER NOT NULL DEFAULT 0 CHECK (breakfast_price_minor >= 0),
        lunch_price_minor INTEGER NOT NULL DEFAULT 0 CHECK (lunch_price_minor >= 0),
        dinner_price_minor INTEGER NOT NULL DEFAULT 0 CHECK (dinner_price_minor >= 0),
        currency TEXT NOT NULL DEFAULT 'INR',
        restaurant_hours TEXT NOT NULL DEFAULT '07:00 - 23:00',
        room_service_available INTEGER NOT NULL DEFAULT 1,
        is_active INTEGER NOT NULL DEFAULT 1,
        UNIQUE (hotel_code, plan_code)
    )
    """,
    # 11. dietary_options
    """
    CREATE TABLE IF NOT EXISTS dietary_options (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        hotel_code TEXT NOT NULL REFERENCES hotels(hotel_code) ON DELETE CASCADE,
        diet_type TEXT NOT NULL
            CHECK (diet_type IN ('vegetarian', 'non_vegetarian', 'vegan', 'jain', 'other')),
        label TEXT NOT NULL,
        is_available INTEGER NOT NULL DEFAULT 1,
        notes TEXT NOT NULL DEFAULT '',
        UNIQUE (hotel_code, diet_type)
    )
    """,
    # 12. bookings
    """
    CREATE TABLE IF NOT EXISTS bookings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        booking_ref TEXT NOT NULL UNIQUE,
        idempotency_key TEXT NOT NULL UNIQUE,
        correlation_id TEXT NOT NULL,
        user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        hotel_code TEXT NOT NULL REFERENCES hotels(hotel_code) ON DELETE RESTRICT,
        source_type TEXT NOT NULL DEFAULT 'direct_inventory'
            CHECK (source_type IN ('direct_inventory', 'supplier_mapped', 'external_supplier')),
        inventory_mapped INTEGER NOT NULL DEFAULT 0,
        supplier_id TEXT NOT NULL DEFAULT 'DIRECT',
        guest_name TEXT NOT NULL,
        guest_email TEXT NOT NULL DEFAULT '',
        check_in TEXT NOT NULL,
        check_out TEXT NOT NULL,
        adults INTEGER NOT NULL DEFAULT 2 CHECK (adults >= 1),
        children INTEGER NOT NULL DEFAULT 0 CHECK (children >= 0),
        rooms_count INTEGER NOT NULL DEFAULT 1 CHECK (rooms_count >= 1),
        meal_plan_code TEXT NOT NULL DEFAULT 'RO',
        dietary_preference TEXT NOT NULL DEFAULT 'none',
        room_subtotal_minor INTEGER NOT NULL DEFAULT 0,
        meal_total_minor INTEGER NOT NULL DEFAULT 0,
        tax_minor INTEGER NOT NULL DEFAULT 0,
        fees_minor INTEGER NOT NULL DEFAULT 0,
        total_minor INTEGER NOT NULL DEFAULT 0,
        currency TEXT NOT NULL DEFAULT 'INR',
        status TEXT NOT NULL DEFAULT 'confirmed'
            CHECK (status IN (
                'pending', 'confirmed', 'checked_in', 'checked_out',
                'cancelled', 'no_show', 'pending_reconciliation'
            )),
        price_delta_minor INTEGER NOT NULL DEFAULT 0,
        revalidated_at TEXT,
        is_synthetic INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        CHECK (check_out > check_in)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_bookings_hotel_dates ON bookings(hotel_code, check_in, check_out)",
    "CREATE INDEX IF NOT EXISTS idx_bookings_user ON bookings(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_bookings_corr ON bookings(correlation_id)",
    # 13. booking_rooms
    """
    CREATE TABLE IF NOT EXISTS booking_rooms (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        booking_id INTEGER NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
        room_id INTEGER REFERENCES rooms(id) ON DELETE SET NULL,
        room_type_id INTEGER REFERENCES room_types(id) ON DELETE SET NULL,
        requested_category TEXT NOT NULL DEFAULT '',
        requires_ac INTEGER NOT NULL DEFAULT 1,
        adults INTEGER NOT NULL DEFAULT 2,
        children INTEGER NOT NULL DEFAULT 0,
        nightly_rate_minor INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'reserved',
        created_at TEXT NOT NULL
    )
    """,
    # 14. room_allocations (check_in inclusive, check_out exclusive)
    """
    CREATE TABLE IF NOT EXISTS room_allocations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        booking_id INTEGER NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
        room_id INTEGER NOT NULL REFERENCES rooms(id) ON DELETE RESTRICT,
        hotel_code TEXT NOT NULL REFERENCES hotels(hotel_code) ON DELETE CASCADE,
        check_in TEXT NOT NULL,
        check_out TEXT NOT NULL,
        allocation_mode TEXT NOT NULL DEFAULT 'auto' CHECK (allocation_mode IN ('auto', 'manual')),
        allocated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        status TEXT NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'checked_in', 'checked_out', 'released')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        CHECK (check_out > check_in)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_alloc_room_dates ON room_allocations(room_id, status, check_in, check_out)",
    "CREATE INDEX IF NOT EXISTS idx_alloc_booking ON room_allocations(booking_id)",
    # 15. maintenance_requests
    """
    CREATE TABLE IF NOT EXISTS maintenance_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        hotel_code TEXT NOT NULL REFERENCES hotels(hotel_code) ON DELETE CASCADE,
        room_id INTEGER NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
        category TEXT NOT NULL CHECK (category IN (
            'electrical', 'plumbing', 'air_conditioning', 'cleaning',
            'furniture', 'bathroom', 'internet', 'other'
        )),
        title TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        priority TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN ('low', 'medium', 'high', 'urgent')),
        status TEXT NOT NULL DEFAULT 'Reported'
            CHECK (status IN ('Reported', 'Assigned', 'In Progress', 'Inspection', 'Resolved')),
        reported_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        assigned_to TEXT NOT NULL DEFAULT '',
        start_date TEXT NOT NULL,
        end_date TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        CHECK (end_date > start_date)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_maint_hotel ON maintenance_requests(hotel_code, status)",
    # 16. room_blocks
    """
    CREATE TABLE IF NOT EXISTS room_blocks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        hotel_code TEXT NOT NULL REFERENCES hotels(hotel_code) ON DELETE CASCADE,
        room_id INTEGER NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
        maintenance_request_id INTEGER REFERENCES maintenance_requests(id) ON DELETE CASCADE,
        reason TEXT NOT NULL,
        start_date TEXT NOT NULL,
        end_date TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'released')),
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TEXT NOT NULL,
        CHECK (end_date > start_date)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_blocks_room_dates ON room_blocks(room_id, status, start_date, end_date)",
    # 17. housekeeping_tasks
    """
    CREATE TABLE IF NOT EXISTS housekeeping_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        hotel_code TEXT NOT NULL REFERENCES hotels(hotel_code) ON DELETE CASCADE,
        room_id INTEGER NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
        booking_id INTEGER REFERENCES bookings(id) ON DELETE SET NULL,
        task_type TEXT NOT NULL DEFAULT 'post_checkout'
            CHECK (task_type IN ('post_checkout', 'routine', 'deep_clean', 'inspection')),
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending', 'in_progress', 'completed', 'inspected')),
        assigned_to TEXT NOT NULL DEFAULT '',
        completed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        inspected_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        notes TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hk_hotel ON housekeeping_tasks(hotel_code, status)",
    # 18. guest_reviews
    """
    CREATE TABLE IF NOT EXISTS guest_reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        booking_id INTEGER NOT NULL UNIQUE REFERENCES bookings(id) ON DELETE CASCADE,
        hotel_code TEXT NOT NULL REFERENCES hotels(hotel_code) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        cleanliness INTEGER NOT NULL CHECK (cleanliness BETWEEN 1 AND 5),
        staff INTEGER NOT NULL CHECK (staff BETWEEN 1 AND 5),
        food INTEGER NOT NULL CHECK (food BETWEEN 1 AND 5),
        comfort INTEGER NOT NULL CHECK (comfort BETWEEN 1 AND 5),
        location INTEGER NOT NULL CHECK (location BETWEEN 1 AND 5),
        value_for_money INTEGER NOT NULL CHECK (value_for_money BETWEEN 1 AND 5),
        overall_rating REAL NOT NULL,
        comment TEXT NOT NULL DEFAULT '',
        moderation_status TEXT NOT NULL DEFAULT 'approved'
            CHECK (moderation_status IN ('approved', 'flagged', 'hidden')),
        moderated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_reviews_hotel ON guest_reviews(hotel_code, moderation_status)",
    # 19. review_responses
    """
    CREATE TABLE IF NOT EXISTS review_responses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        review_id INTEGER NOT NULL UNIQUE REFERENCES guest_reviews(id) ON DELETE CASCADE,
        hotel_code TEXT NOT NULL REFERENCES hotels(hotel_code) ON DELETE CASCADE,
        owner_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        response_text TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    # 20. notifications
    """
    CREATE TABLE IF NOT EXISTS notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        category TEXT NOT NULL DEFAULT 'system',
        title TEXT NOT NULL,
        message TEXT NOT NULL,
        is_read INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_notif_user ON notifications(user_id, is_read)",
    # 21. audit_logs
    """
    CREATE TABLE IF NOT EXISTS audit_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        actor_role TEXT NOT NULL DEFAULT 'system',
        action TEXT NOT NULL,
        resource_type TEXT NOT NULL,
        resource_id TEXT NOT NULL DEFAULT '',
        correlation_id TEXT NOT NULL DEFAULT '',
        details_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs(created_at)",
    # Auxiliary persistent guest bookmarks table
    """
    CREATE TABLE IF NOT EXISTS saved_hotels (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        hotel_code TEXT NOT NULL REFERENCES hotels(hotel_code) ON DELETE CASCADE,
        created_at TEXT NOT NULL,
        PRIMARY KEY (user_id, hotel_code)
    )
    """,
    # Phase 3.5C: Owner Occupancy & Child-Age Pricing Rules
    """
    CREATE TABLE IF NOT EXISTS room_pricing_rules (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        hotel_code TEXT NOT NULL REFERENCES hotels(hotel_code) ON DELETE CASCADE,
        category TEXT NOT NULL DEFAULT 'DEFAULT',
        included_adults INTEGER NOT NULL DEFAULT 2 CHECK (included_adults >= 1),
        max_adults INTEGER NOT NULL DEFAULT 4 CHECK (max_adults >= 1),
        max_children INTEGER NOT NULL DEFAULT 2 CHECK (max_children >= 0),
        max_occupancy INTEGER NOT NULL DEFAULT 5 CHECK (max_occupancy >= 1),
        extra_adult_charge_minor INTEGER NOT NULL DEFAULT 120000 CHECK (extra_adult_charge_minor >= 0),
        complimentary_child_max_age INTEGER NOT NULL DEFAULT 5 CHECK (complimentary_child_max_age BETWEEN 0 AND 17),
        child_age_bands_json TEXT NOT NULL DEFAULT '[]',
        extra_bed_available INTEGER NOT NULL DEFAULT 1,
        extra_bed_rate_minor INTEGER NOT NULL DEFAULT 90000 CHECK (extra_bed_rate_minor >= 0),
        tax_rate_bps INTEGER NOT NULL DEFAULT 1200 CHECK (tax_rate_bps BETWEEN 0 AND 3000),
        mandatory_fee_minor INTEGER NOT NULL DEFAULT 25000 CHECK (mandatory_fee_minor >= 0),
        updated_at TEXT NOT NULL,
        UNIQUE (hotel_code, category)
    )
    """,
    # Phase 3.5D: User Notification Preferences & Quiet Hours
    """
    CREATE TABLE IF NOT EXISTS notification_preferences (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        booking_alerts INTEGER NOT NULL DEFAULT 1,
        price_alerts INTEGER NOT NULL DEFAULT 1,
        checkin_reminders INTEGER NOT NULL DEFAULT 1,
        travel_alerts INTEGER NOT NULL DEFAULT 1,
        owner_alerts INTEGER NOT NULL DEFAULT 1,
        review_reminders INTEGER NOT NULL DEFAULT 1,
        browser_push_enabled INTEGER NOT NULL DEFAULT 0,
        quiet_hours_enabled INTEGER NOT NULL DEFAULT 0,
        quiet_start TEXT NOT NULL DEFAULT '22:00',
        quiet_end TEXT NOT NULL DEFAULT '07:00',
        updated_at TEXT NOT NULL
    )
    """,
    # Phase 3.5F: Phone OTP challenges (HMAC-hashed, never plaintext)
    """
    CREATE TABLE IF NOT EXISTS phone_otps (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        phone_e164 TEXT NOT NULL,
        otp_hash TEXT NOT NULL,
        purpose TEXT NOT NULL DEFAULT 'login',
        expires_at TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL DEFAULT 5,
        used_at TEXT,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_phone_otps_phone ON phone_otps(phone_e164, created_at)",
    # Phase 3.5F: WebAuthn Passkey Credentials & Single-Use Challenges
    """
    CREATE TABLE IF NOT EXISTS passkey_credentials (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        credential_id TEXT NOT NULL UNIQUE,
        public_key_b64 TEXT NOT NULL,
        sign_count INTEGER NOT NULL DEFAULT 0,
        device_name TEXT NOT NULL DEFAULT 'Passkey Device',
        transports_json TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL,
        last_used_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS webauthn_challenges (
        challenge_id TEXT PRIMARY KEY,
        user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
        challenge_b64 TEXT NOT NULL,
        flow TEXT NOT NULL CHECK (flow IN ('register', 'authenticate')),
        expires_at TEXT NOT NULL,
        used_at TEXT,
        created_at TEXT NOT NULL
    )
    """,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _demo_password(env_var: str) -> str | None:
    val = os.environ.get(env_var, "").strip()
    return val if len(val) >= 8 else None


def _apply_phase3_5_column_upgrades(conn: sqlite3.Connection) -> None:
    """Additive, idempotent column upgrades on existing tables (zero destructive changes)."""
    u_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
    if "phone_country_code" not in u_cols:
        conn.execute("ALTER TABLE users ADD COLUMN phone_country_code TEXT NOT NULL DEFAULT '+91'")
    if "phone_verified" not in u_cols:
        conn.execute("ALTER TABLE users ADD COLUMN phone_verified INTEGER NOT NULL DEFAULT 0")
    if "google_sub" not in u_cols:
        conn.execute("ALTER TABLE users ADD COLUMN google_sub TEXT")

    n_cols = {r[1] for r in conn.execute("PRAGMA table_info(notifications)").fetchall()}
    if "dedup_key" not in n_cols:
        conn.execute("ALTER TABLE notifications ADD COLUMN dedup_key TEXT")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_notif_user_dedup ON notifications(user_id, dedup_key) WHERE dedup_key IS NOT NULL"
    )

    b_cols = {r[1] for r in conn.execute("PRAGMA table_info(bookings)").fetchall()}
    if "extra_adult_minor" not in b_cols:
        conn.execute("ALTER TABLE bookings ADD COLUMN extra_adult_minor INTEGER NOT NULL DEFAULT 0")
    if "child_charges_minor" not in b_cols:
        conn.execute("ALTER TABLE bookings ADD COLUMN child_charges_minor INTEGER NOT NULL DEFAULT 0")
    if "extras_minor" not in b_cols:
        conn.execute("ALTER TABLE bookings ADD COLUMN extras_minor INTEGER NOT NULL DEFAULT 0")
    if "children_ages_json" not in b_cols:
        conn.execute("ALTER TABLE bookings ADD COLUMN children_ages_json TEXT NOT NULL DEFAULT '[]'")
    if "room_guests_json" not in b_cols:
        conn.execute("ALTER TABLE bookings ADD COLUMN room_guests_json TEXT NOT NULL DEFAULT '[]'")


def run_migrations(
    db_path: str | Path = DEFAULT_DB_PATH,
    *,
    seed_demo_accounts: bool = True,
    include_india_extended: bool = True,
    include_kaggle_curated: bool = False,
) -> dict[str, Any]:
    """Run idempotent additive migrations and optionally seed synthetic demo data on HTL_* properties."""
    init_db(
        db_path,
        include_india_extended=include_india_extended,
        include_kaggle_curated=include_kaggle_curated,
    )
    conn = get_connection(db_path)
    try:
        for stmt in SCHEMA_STATEMENTS:
            conn.execute(stmt)
        _apply_phase3_5_column_upgrades(conn)
        ensure_phase3_6_tables_and_seed(conn)

        for role_name, desc in ALL_ROLES:
            conn.execute(
                "INSERT OR IGNORE INTO roles (name, description) VALUES (?, ?)",
                (role_name, desc),
            )

        if seed_demo_accounts:
            _seed_synthetic_accounts_and_inventory(conn)

        conn.commit()
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
        ]
        return {"status": "ok", "table_count": len(tables), "tables": tables}
    finally:
        conn.close()


def _ensure_user(
    conn: sqlite3.Connection,
    *,
    email: str,
    full_name: str,
    password: str,
    role_name: str,
    account_status: str = "active",
    phone: str = "",
    is_synthetic: int = 1,
) -> int:
    row = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    now = _now_iso()
    if row is None:
        pw_hash = hash_password(password)
        cur = conn.execute(
            """
            INSERT INTO users (email, full_name, password_hash, account_status, phone, is_synthetic, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (email, full_name, pw_hash, account_status, phone, is_synthetic, now, now),
        )
        user_id = int(cur.lastrowid)
    else:
        user_id = int(row["id"])

    role_row = conn.execute("SELECT id FROM roles WHERE name = ?", (role_name,)).fetchone()
    if role_row is not None:
        conn.execute(
            "INSERT OR IGNORE INTO user_roles (user_id, role_id, assigned_at) VALUES (?, ?, ?)",
            (user_id, int(role_row["id"]), now),
        )
    return user_id


def _seed_synthetic_accounts_and_inventory(conn: sqlite3.Connection) -> None:
    """Seed synthetic inventory on HTL_* properties and optional demo accounts strictly from env vars.

    Never embeds working privileged passwords in source code; supply `ROUTEIQ_DEMO_*_PW`
    environment variables (or run `scripts/seed_demo_accounts.py --generate-local`) to
    provision local demonstration accounts.
    """
    now = _now_iso()

    admin_pw = _demo_password("ROUTEIQ_DEMO_ADMIN_PW")
    exec_pw = _demo_password("ROUTEIQ_DEMO_EXEC_PW")
    owner_pw = _demo_password("ROUTEIQ_DEMO_OWNER_PW")
    agent_pw = _demo_password("ROUTEIQ_DEMO_AGENT_PW")
    guest_pw = _demo_password("ROUTEIQ_DEMO_GUEST_PW")

    admin_id = (
        _ensure_user(
            conn,
            email="admin@routeiq.local",
            full_name="Platform Admin (Synthetic Demo)",
            password=admin_pw,
            role_name="admin",
            phone="+91-80-4000-0001",
        )
        if admin_pw
        else None
    )
    if exec_pw:
        _ensure_user(
            conn,
            email="executive@routeiq.local",
            full_name="Executive Analyst (Synthetic Demo)",
            password=exec_pw,
            role_name="executive",
            phone="+91-80-4000-0002",
        )
    owner_id = (
        _ensure_user(
            conn,
            email="owner@routeiq.local",
            full_name="Synthetic Hotel Operator",
            password=owner_pw,
            role_name="hotel_owner",
            phone="+91-80-4000-0003",
        )
        if owner_pw
        else None
    )
    if agent_pw:
        _ensure_user(
            conn,
            email="agent@routeiq.local",
            full_name="Approved Travel Agent (Synthetic Demo)",
            password=agent_pw,
            role_name="travel_agent",
            phone="+91-80-4000-0004",
        )
    guest_id = (
        _ensure_user(
            conn,
            email="guest@routeiq.local",
            full_name="Demo Guest Traveler",
            password=guest_pw,
            role_name="guest",
            phone="+91-98-0000-0005",
        )
        if guest_pw
        else None
    )

    # Assign synthetic owner ONLY to synthetic HTL_* properties (never real-world KGL_* properties!)
    synthetic_owner_hotels = ("HTL_BEN_001", "HTL_BEN_002")
    for hcode in synthetic_owner_hotels:
        hrow = conn.execute(
            "SELECT hotel_code, data_source FROM hotels WHERE hotel_code = ?",
            (hcode,),
        ).fetchone()
        if hrow is None or hrow["data_source"] != "SYNTHETIC":
            continue

        if owner_id is not None:
            conn.execute(
                """
                INSERT OR IGNORE INTO hotel_owners (user_id, hotel_code, approval_status, approved_by, is_synthetic, created_at)
                VALUES (?, ?, 'approved', ?, 1, ?)
                """,
                (owner_id, hcode, admin_id, now),
            )

        # Seed room types if missing
        rt_specs = [
            ("Standard Non-AC", "Standard", "non_ac", "queen", 2, 0, 2, 260000, "Comfortable budget stay with ceiling fan & Wi-Fi"),
            ("Deluxe AC King", "Deluxe", "ac", "king", 2, 1, 3, 520000, "Air-conditioned Deluxe room with city view & workspace"),
            ("Executive Suite", "Suite", "ac", "king", 3, 2, 4, 890000, "Spacious suite with lounge, balcony, and breakfast lounge access"),
        ]
        rt_ids: dict[str, int] = {}
        for name, cat, ac, bed, ma, mc, mo, price_m, desc in rt_specs:
            conn.execute(
                """
                INSERT OR IGNORE INTO room_types (
                    hotel_code, name, category, ac_type, bed_type,
                    max_adults, max_children, max_occupancy, base_price_minor,
                    currency, description, is_active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'INR', ?, 1, ?)
                """,
                (hcode, name, cat, ac, bed, ma, mc, mo, price_m, desc, now),
            )
            r = conn.execute(
                "SELECT id FROM room_types WHERE hotel_code = ? AND name = ?",
                (hcode, name),
            ).fetchone()
            rt_ids[cat] = int(r["id"])

        # Seed physical rooms if property has none yet
        existing_rooms = int(
            conn.execute("SELECT COUNT(*) FROM rooms WHERE hotel_code = ?", (hcode,)).fetchone()[0]
        )
        if existing_rooms == 0:
            rooms_seed = [
                ("101", 1, "Standard", "non_ac", "queen", 2, 0, 2, 260000, 1, 1, "attached_shower", 1, 0, "non_smoking", 1, "clean_ready"),
                ("102", 1, "Standard", "non_ac", "twin", 2, 0, 2, 270000, 1, 1, "attached_shower", 0, 0, "non_smoking", 1, "clean_ready"),
                ("201", 2, "Deluxe", "ac", "king", 2, 1, 3, 520000, 1, 1, "attached_rain_shower", 0, 1, "non_smoking", 1, "clean_ready"),
                ("202", 2, "Deluxe", "ac", "king", 2, 1, 3, 520000, 1, 1, "attached_rain_shower", 1, 1, "non_smoking", 1, "clean_ready"),
                ("301", 3, "Suite", "ac", "king", 3, 2, 4, 890000, 1, 1, "bathtub_and_shower", 0, 1, "non_smoking", 1, "clean_ready"),
            ]
            for rspec in rooms_seed:
                (
                    rnum, flr, cat, ac, bed, ma, mc, mo, price_m,
                    wifi, tv, bath, acc, balc, smoke, rs, cond,
                ) = rspec
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO rooms (
                        hotel_code, room_type_id, room_number, floor, category, ac_type, bed_type,
                        max_adults, max_children, max_occupancy, base_price_minor, currency,
                        wifi, television, bathroom_type, accessible, balcony, smoking_policy,
                        room_service, room_condition, image_url, is_active, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'INR', ?, ?, ?, ?, ?, ?, ?, ?, '/static/img/hotel-room.svg', 1, ?, ?)
                    """,
                    (
                        hcode, rt_ids[cat], rnum, flr, cat, ac, bed, ma, mc, mo, price_m,
                        wifi, tv, bath, acc, balc, smoke, rs, cond, now, now,
                    ),
                )
                rid = int(cur.lastrowid) if cur.lastrowid else None
                if rid:
                    for akey, alabel, aval in [
                        ("wifi", "High-Speed Wi-Fi", wifi),
                        ("tv", "Smart Television", tv),
                        ("balcony", "Private Balcony", balc),
                        ("accessible", "Wheelchair Accessible", acc),
                        ("room_service", "24h Room Service", rs),
                    ]:
                        conn.execute(
                            "INSERT OR IGNORE INTO room_amenities (room_id, amenity_key, amenity_label, available) VALUES (?, ?, ?, ?)",
                            (rid, akey, alabel, aval),
                        )

        # Seed meal plans (minor units: paise)
        meal_specs = [
            ("RO", "Room Only", 0, 0, 0, "07:00 - 23:00", 1),
            ("BB", "Breakfast Included", 45000, 0, 0, "07:00 - 10:30", 1),
            ("HB", "Half Board", 45000, 0, 75000, "07:00 - 22:30", 1),
            ("FB", "Full Board", 45000, 65000, 75000, "07:00 - 23:00", 1),
        ]
        for pcode, pname, b_m, l_m, d_m, hrs, rs in meal_specs:
            conn.execute(
                """
                INSERT OR IGNORE INTO meal_plans (
                    hotel_code, plan_code, plan_name,
                    breakfast_price_minor, lunch_price_minor, dinner_price_minor,
                    currency, restaurant_hours, room_service_available, is_active
                ) VALUES (?, ?, ?, ?, ?, ?, 'INR', ?, ?, 1)
                """,
                (hcode, pcode, pname, b_m, l_m, d_m, hrs, rs),
            )

        # Seed dietary options (separate from meal plan inclusion)
        diet_specs = [
            ("vegetarian", "Vegetarian Kitchen", 1, "Dedicated vegetarian menu available daily"),
            ("non_vegetarian", "Non-Vegetarian Specialties", 1, "Regional and continental non-veg selections"),
            ("vegan", "Plant-Based / Vegan", 1, "Prepared on request with dairy-free ingredients"),
            ("jain", "Jain Friendly", 1, "No onion/garlic preparations on prior notice"),
        ]
        for dtype, dlabel, avail, dnotes in diet_specs:
            conn.execute(
                """
                INSERT OR IGNORE INTO dietary_options (hotel_code, diet_type, label, is_available, notes)
                VALUES (?, ?, ?, ?, ?)
                """,
                (hcode, dtype, dlabel, avail, dnotes),
            )

        # Seed default occupancy pricing rules for synthetic HTL_* owner properties
        default_bands = json.dumps(
            [
                {"min_age": 0, "max_age": 5, "charge_minor": 0, "label": "Complimentary (0-5 yrs)"},
                {"min_age": 6, "max_age": 11, "charge_minor": 65000, "label": "Child Rate (6-11 yrs)"},
                {"min_age": 12, "max_age": 17, "charge_minor": 100000, "label": "Teen Rate (12-17 yrs)"},
            ]
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO room_pricing_rules (
                hotel_code, category, included_adults, max_adults, max_children, max_occupancy,
                extra_adult_charge_minor, complimentary_child_max_age, child_age_bands_json,
                extra_bed_available, extra_bed_rate_minor, tax_rate_bps, mandatory_fee_minor, updated_at
            ) VALUES (?, 'DEFAULT', 2, 4, 2, 5, 120000, 5, ?, 1, 90000, 1200, 25000, ?)
            """,
            (hcode, default_bands, now),
        )

        # Seed default rate plans if none exist
        existing_rp = int(
            conn.execute("SELECT COUNT(*) FROM rate_plans WHERE hotel_code = ?", (hcode,)).fetchone()[0]
        )
        if existing_rp == 0:
            for cat, rtid in rt_ids.items():
                conn.execute(
                    """
                    INSERT INTO rate_plans (
                        hotel_code, room_type_id, name, meal_plan_code, refundable,
                        cancel_deadline_hrs, payment_terms, price_modifier_minor,
                        tax_rate_bps, currency, is_active, created_at
                    ) VALUES (?, ?, ?, 'BB', 1, 24, 'pay_now', 0, 1200, 'INR', 1, ?)
                    """,
                    (hcode, rtid, f"{cat} Flexible Breakfast", now),
                )

    # Seed one completed synthetic stay for demo guest so guest can test verified feedback
    existing_demo_bk = conn.execute(
        "SELECT id FROM bookings WHERE idempotency_key = 'idem-seed-completed-stay-01'"
    ).fetchone()
    if existing_demo_bk is None and guest_id is not None:
        h_exists = conn.execute("SELECT 1 FROM hotels WHERE hotel_code = 'HTL_BEN_001'").fetchone()
        if h_exists:
            conn.execute(
                """
                INSERT INTO bookings (
                    booking_ref, idempotency_key, correlation_id, user_id, hotel_code,
                    source_type, inventory_mapped, supplier_id, guest_name, guest_email,
                    check_in, check_out, adults, children, rooms_count,
                    meal_plan_code, dietary_preference,
                    room_subtotal_minor, meal_total_minor, tax_minor, fees_minor, total_minor,
                    currency, status, is_synthetic, created_at, updated_at
                ) VALUES (
                    'RIQ-DEMO-1001', 'idem-seed-completed-stay-01', 'corr-seed-1001', ?, 'HTL_BEN_001',
                    'direct_inventory', 1, 'DIRECT', 'Demo Guest Traveler', 'guest@routeiq.local',
                    '2026-11-10', '2026-11-12', 2, 0, 1,
                    'BB', 'vegetarian',
                    1040000, 180000, 146400, 25000, 1391400,
                    'INR', 'checked_out', 1, ?, ?
                )
                """,
                (guest_id, now, now),
            )
            conn.execute(
                """
                INSERT INTO notifications (user_id, category, title, message, is_read, created_at)
                VALUES (?, 'stay', 'Welcome to TBO RouteIQ', 'Your completed synthetic stay RIQ-DEMO-1001 is eligible for verified guest feedback.', 0, ?)
                """,
                (guest_id, now),
            )
