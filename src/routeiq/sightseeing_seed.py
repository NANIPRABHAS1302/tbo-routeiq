"""Additive SQLite Schema & Reproducible Synthetic Sightseeing Dataset (Phase 3.6C).

Creates 9 Sightseeing tables plus `canonical_property_mappings` (non-destructive hotel
identity mapping) and seeds 30 distinct synthetic attractions across 5 destinations
(Bengaluru, Hyderabad, Goa, Dubai, Singapore) covering all 9 required attraction categories,
with multiple equivalent and deliberately incompatible supplier offers per attraction.

All seeded sightseeing offers are explicitly marked `is_synthetic = 1` and
`data_label = 'SYNTHETIC_SUPPLIER_OFFER'` — never fabricating live attraction integrations
or real-world admission contracts.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import sqlite3
from typing import Any

PHASE3_6_SCHEMA_STATEMENTS: tuple[str, ...] = (
    # Non-destructive canonical hotel identity mappings (preserves original supplier records)
    """
    CREATE TABLE IF NOT EXISTS canonical_property_mappings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        canonical_hotel_id TEXT NOT NULL,
        supplier_id TEXT NOT NULL,
        supplier_property_id TEXT NOT NULL,
        property_name TEXT NOT NULL,
        normalized_name TEXT NOT NULL,
        decision TEXT NOT NULL CHECK (decision IN ('MATCHED', 'REVIEW_REQUIRED', 'DISTINCT', 'ADMIN_APPROVED', 'ADMIN_REJECTED')),
        confidence_score REAL NOT NULL DEFAULT 0.0,
        decision_reason TEXT NOT NULL DEFAULT '',
        reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        is_synthetic INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE (supplier_id, supplier_property_id)
    )
    """,
    # 1. attractions
    """
    CREATE TABLE IF NOT EXISTS attractions (
        attraction_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        destination TEXT NOT NULL,
        country TEXT NOT NULL,
        category TEXT NOT NULL CHECK (category IN (
            'historical_monument', 'museum', 'theme_park', 'adventure',
            'wildlife', 'guided_city_tour', 'water_activity', 'cultural', 'observation_deck'
        )),
        overview TEXT NOT NULL,
        itinerary_json TEXT NOT NULL DEFAULT '[]',
        pickup_details TEXT NOT NULL DEFAULT '',
        eligibility_restrictions TEXT NOT NULL DEFAULT 'All ages welcome',
        lat REAL NOT NULL,
        lon REAL NOT NULL,
        image_url TEXT NOT NULL DEFAULT '/static/img/hotel-exterior.svg',
        content_completeness REAL NOT NULL DEFAULT 0.85,
        is_synthetic INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_attractions_dest_cat ON attractions(destination, category)",
    # 2. sightseeing_products
    """
    CREATE TABLE IF NOT EXISTS sightseeing_products (
        product_id TEXT PRIMARY KEY,
        attraction_id TEXT NOT NULL REFERENCES attractions(attraction_id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        experience_variant TEXT NOT NULL DEFAULT 'standard',
        ticket_category TEXT NOT NULL DEFAULT 'adult',
        access_type TEXT NOT NULL DEFAULT 'standard',
        duration_minutes INTEGER NOT NULL CHECK (duration_minutes > 0),
        start_time_validity TEXT NOT NULL DEFAULT 'flexible',
        transfer_included INTEGER NOT NULL DEFAULT 0,
        transfer_type TEXT NOT NULL DEFAULT 'none',
        pickup_area TEXT NOT NULL DEFAULT 'none',
        meal_included INTEGER NOT NULL DEFAULT 0,
        meal_type TEXT NOT NULL DEFAULT 'none',
        guided INTEGER NOT NULL DEFAULT 0,
        guide_language TEXT NOT NULL DEFAULT 'none',
        activity_options_json TEXT NOT NULL DEFAULT '[]',
        age_restriction TEXT NOT NULL DEFAULT 'all_ages',
        is_synthetic INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    )
    """,
    # 3. sightseeing_supplier_offers
    """
    CREATE TABLE IF NOT EXISTS sightseeing_supplier_offers (
        offer_id TEXT PRIMARY KEY,
        product_id TEXT NOT NULL REFERENCES sightseeing_products(product_id) ON DELETE CASCADE,
        attraction_id TEXT NOT NULL REFERENCES attractions(attraction_id) ON DELETE CASCADE,
        supplier_id TEXT NOT NULL,
        supplier_title TEXT NOT NULL,
        access_type TEXT NOT NULL DEFAULT 'standard',
        duration_raw TEXT NOT NULL,
        duration_minutes INTEGER NOT NULL,
        start_time_validity TEXT NOT NULL DEFAULT 'flexible',
        transfer_included INTEGER NOT NULL DEFAULT 0,
        transfer_type TEXT NOT NULL DEFAULT 'none',
        pickup_area TEXT NOT NULL DEFAULT 'none',
        meal_included INTEGER NOT NULL DEFAULT 0,
        meal_type TEXT NOT NULL DEFAULT 'none',
        guided INTEGER NOT NULL DEFAULT 0,
        guide_language TEXT NOT NULL DEFAULT 'none',
        ticket_category TEXT NOT NULL DEFAULT 'adult',
        age_restriction TEXT NOT NULL DEFAULT 'all_ages',
        refundable INTEGER NOT NULL DEFAULT 1,
        cancel_deadline_hrs INTEGER NOT NULL DEFAULT 24,
        payment_terms TEXT NOT NULL DEFAULT 'pay_now',
        adult_price_minor INTEGER NOT NULL CHECK (adult_price_minor >= 0),
        child_price_minor INTEGER NOT NULL CHECK (child_price_minor >= 0),
        tax_rate_bps INTEGER NOT NULL DEFAULT 1200,
        currency TEXT NOT NULL DEFAULT 'INR',
        supplier_reliability REAL NOT NULL DEFAULT 0.90,
        net_cost_minor INTEGER NOT NULL DEFAULT 0,
        available INTEGER NOT NULL DEFAULT 1,
        data_label TEXT NOT NULL DEFAULT 'SYNTHETIC_SUPPLIER_OFFER',
        is_synthetic INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_ss_offers_attr ON sightseeing_supplier_offers(attraction_id, available)",
    # 4. sightseeing_inclusions
    """
    CREATE TABLE IF NOT EXISTS sightseeing_inclusions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id TEXT NOT NULL REFERENCES sightseeing_products(product_id) ON DELETE CASCADE,
        item_type TEXT NOT NULL CHECK (item_type IN ('included', 'excluded')),
        description TEXT NOT NULL,
        UNIQUE (product_id, item_type, description)
    )
    """,
    # 5. sightseeing_time_slots
    """
    CREATE TABLE IF NOT EXISTS sightseeing_time_slots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id TEXT NOT NULL REFERENCES sightseeing_products(product_id) ON DELETE CASCADE,
        slot_label TEXT NOT NULL,
        start_time TEXT NOT NULL,
        capacity INTEGER NOT NULL DEFAULT 25,
        UNIQUE (product_id, slot_label)
    )
    """,
    # 6. sightseeing_inventory
    """
    CREATE TABLE IF NOT EXISTS sightseeing_inventory (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        offer_id TEXT NOT NULL REFERENCES sightseeing_supplier_offers(offer_id) ON DELETE CASCADE,
        activity_date TEXT NOT NULL,
        available_units INTEGER NOT NULL DEFAULT 20 CHECK (available_units >= 0),
        status TEXT NOT NULL DEFAULT 'available' CHECK (status IN ('available', 'limited', 'sold_out')),
        UNIQUE (offer_id, activity_date)
    )
    """,
    # 7. sightseeing_match_groups
    """
    CREATE TABLE IF NOT EXISTS sightseeing_match_groups (
        match_group_id TEXT PRIMARY KEY,
        attraction_id TEXT NOT NULL REFERENCES attractions(attraction_id) ON DELETE CASCADE,
        canonical_title TEXT NOT NULL,
        commercial_signature TEXT NOT NULL,
        offer_ids_json TEXT NOT NULL DEFAULT '[]',
        supplier_count INTEGER NOT NULL DEFAULT 1,
        lowest_adult_price_minor INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """,
    # 8. sightseeing_bookings
    """
    CREATE TABLE IF NOT EXISTS sightseeing_bookings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        booking_ref TEXT NOT NULL UNIQUE,
        idempotency_key TEXT NOT NULL UNIQUE,
        correlation_id TEXT NOT NULL,
        user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        attraction_id TEXT NOT NULL REFERENCES attractions(attraction_id) ON DELETE RESTRICT,
        product_id TEXT NOT NULL REFERENCES sightseeing_products(product_id) ON DELETE RESTRICT,
        offer_id TEXT NOT NULL REFERENCES sightseeing_supplier_offers(offer_id) ON DELETE RESTRICT,
        supplier_id TEXT NOT NULL,
        guest_name TEXT NOT NULL,
        guest_email TEXT NOT NULL DEFAULT '',
        activity_date TEXT NOT NULL,
        time_slot TEXT NOT NULL DEFAULT '09:30',
        adults INTEGER NOT NULL DEFAULT 2 CHECK (adults >= 1),
        children INTEGER NOT NULL DEFAULT 0 CHECK (children >= 0),
        children_ages_json TEXT NOT NULL DEFAULT '[]',
        subtotal_minor INTEGER NOT NULL DEFAULT 0,
        tax_minor INTEGER NOT NULL DEFAULT 0,
        total_minor INTEGER NOT NULL DEFAULT 0,
        currency TEXT NOT NULL DEFAULT 'INR',
        status TEXT NOT NULL DEFAULT 'confirmed' CHECK (status IN ('pending', 'confirmed', 'cancelled')),
        is_synthetic INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_ss_bookings_user ON sightseeing_bookings(user_id, created_at)",
    # 9. sightseeing_reviews
    """
    CREATE TABLE IF NOT EXISTS sightseeing_reviews (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        attraction_id TEXT NOT NULL REFERENCES attractions(attraction_id) ON DELETE CASCADE,
        user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        booking_id INTEGER REFERENCES sightseeing_bookings(id) ON DELETE SET NULL,
        rating REAL NOT NULL CHECK (rating >= 1.0 AND rating <= 5.0),
        comment TEXT NOT NULL DEFAULT '',
        is_verified INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    )
    """,
)

# 30 distinct synthetic attractions across 5 destinations covering all 9 required categories
_ATTRACTIONS_SEED: tuple[tuple[Any, ...], ...] = (
    # Bengaluru (6)
    ("ATT_BLR_01", "Bengaluru Heritage Palace & Royal Courtyard", "Bengaluru", "India", "historical_monument", 12.9988, 77.5921, 145000, "09:30", "12:00"),
    ("ATT_BLR_02", "Deccan Aerospace & Science Discovery Museum", "Bengaluru", "India", "museum", 12.9752, 77.5963, 95000, "10:00", "14:00"),
    ("ATT_BLR_03", "Nandi Hills Sunrise Trek & Paragliding Ridge", "Bengaluru", "India", "adventure", 13.3702, 77.6835, 290000, "05:30", "11:00"),
    ("ATT_BLR_04", "Bannerghatta Eco Safari & Butterfly Conservatory", "Bengaluru", "India", "wildlife", 12.8007, 77.5778, 195000, "09:00", "13:30"),
    ("ATT_BLR_05", "Old Bengaluru Botanical & Heritage Walking Tour", "Bengaluru", "India", "guided_city_tour", 12.9507, 77.5848, 125000, "08:30", "16:00"),
    ("ATT_BLR_06", "Mysore Silk & Classical Carnatic Cultural Evening", "Bengaluru", "India", "cultural", 12.9716, 77.5946, 175000, "18:00", "20:00"),
    # Hyderabad (6)
    ("ATT_HYD_01", "Golconda Citadel Acoustic & Fortress Tour", "Hyderabad", "India", "historical_monument", 17.3833, 78.4011, 135000, "09:00", "15:00"),
    ("ATT_HYD_02", "Salar Heritage Art & Antiques Museum", "Hyderabad", "India", "museum", 17.3713, 78.4804, 110000, "10:00", "14:30"),
    ("ATT_HYD_03", "Deccan Cinema World & Studio Theme Park", "Hyderabad", "India", "theme_park", 17.2543, 78.6808, 320000, "09:30", "11:00"),
    ("ATT_HYD_04", "Charminar & Laad Bazaar Guided Heritage Circuit", "Hyderabad", "India", "guided_city_tour", 17.3616, 78.4747, 140000, "09:00", "16:30"),
    ("ATT_HYD_05", "Hussain Sagar Sunset Catamaran & Laser Cruise", "Hyderabad", "India", "water_activity", 17.4239, 78.4738, 155000, "17:00", "18:30"),
    ("ATT_HYD_06", "Nizam Royal Culinary & Qawwali Cultural Night", "Hyderabad", "India", "cultural", 17.3590, 78.4718, 220000, "19:00", "20:30"),
    # Goa (6)
    ("ATT_GOA_01", "Aguada Coastal Fort & Lighthouse Walk", "Goa", "India", "historical_monument", 15.4920, 73.7737, 120000, "09:00", "15:30"),
    ("ATT_GOA_02", "Grand Island Reef Snorkeling & Dolphin Cruise", "Goa", "India", "water_activity", 15.3510, 73.7730, 285000, "08:00", "10:30"),
    ("ATT_GOA_03", "Dudhsagar Cascade Jeep & Spice Plantation Expedition", "Goa", "India", "adventure", 15.3144, 74.3143, 340000, "07:00", "08:30"),
    ("ATT_GOA_04", "Salim Ali Mangrove Sanctuary Birding Boat Safari", "Goa", "India", "wildlife", 15.5126, 73.8698, 185000, "07:30", "15:00"),
    ("ATT_GOA_05", "Fontainhas Latin Quarter & Old Goa Guided Tour", "Goa", "India", "guided_city_tour", 15.4989, 73.8299, 145000, "09:30", "15:30"),
    ("ATT_GOA_06", "Mandovi Heritage Folk Dance & Konkan Sunset Cruise", "Goa", "India", "cultural", 15.5015, 73.8278, 165000, "17:30", "19:00"),
    # Dubai (6)
    ("ATT_DXB_01", "Skyline Spire Level 124 & 148 Observation Deck", "Dubai", "UAE", "observation_deck", 25.1972, 55.2744, 520000, "10:00", "17:00"),
    ("ATT_DXB_02", "Al Fahidi Creek Museum & Future Pavilion", "Dubai", "UAE", "museum", 25.2632, 55.2972, 240000, "10:00", "14:00"),
    ("ATT_DXB_03", "Arabian Desert Dune Bashing & Camp Adventure", "Dubai", "UAE", "adventure", 24.8555, 55.6619, 440000, "15:00", "16:00"),
    ("ATT_DXB_04", "Dubai Marina Luxury Yacht & Palm Water Tour", "Dubai", "UAE", "water_activity", 25.0805, 55.1403, 490000, "11:00", "16:30"),
    ("ATT_DXB_05", "Desert Oasis Adventure & Motion Theme Park", "Dubai", "UAE", "theme_park", 24.9197, 55.0072, 580000, "10:00", "11:30"),
    ("ATT_DXB_06", "Old Dubai Souks, Abra Crossing & Heritage Tour", "Dubai", "UAE", "guided_city_tour", 25.2677, 55.2962, 260000, "09:30", "15:00"),
    # Singapore (6)
    ("ATT_SIN_01", "Marina Bay SkyPark Panoramic Observation Deck", "Singapore", "Singapore", "observation_deck", 1.2834, 103.8607, 460000, "10:00", "18:00"),
    ("ATT_SIN_02", "Sentosa Island Cinematic Rides Theme Park", "Singapore", "Singapore", "theme_park", 1.2540, 103.8238, 620000, "10:00", "11:00"),
    ("ATT_SIN_03", "Mandai Nocturnal Wildlife & Rain Forest Safari", "Singapore", "Singapore", "wildlife", 1.4022, 103.7881, 410000, "18:30", "20:00"),
    ("ATT_SIN_04", "National Heritage & Peranakan Culture Museum", "Singapore", "Singapore", "museum", 1.2966, 103.8485, 210000, "10:00", "14:00"),
    ("ATT_SIN_05", "Clarke Quay Riverboat & Marina Laser Cruise", "Singapore", "Singapore", "water_activity", 1.2897, 103.8465, 255000, "17:00", "19:30"),
    ("ATT_SIN_06", "Chinatown, Little India & Kampong Glam Cultural Walk", "Singapore", "Singapore", "cultural", 1.2830, 103.8440, 230000, "09:30", "15:00"),
)

_CATEGORY_IMAGES: dict[str, str] = {
    "historical_monument": "/static/img/hotel-exterior.svg",
    "museum": "/static/img/hotel-room.svg",
    "theme_park": "/static/img/hotel-dining.svg",
    "adventure": "/static/img/hotel-exterior.svg",
    "wildlife": "/static/img/hotel-exterior.svg",
    "guided_city_tour": "/static/img/hotel-exterior.svg",
    "water_activity": "/static/img/hotel-dining.svg",
    "cultural": "/static/img/hotel-dining.svg",
    "observation_deck": "/static/img/hotel-exterior.svg",
}


def ensure_phase3_6_tables_and_seed(conn: sqlite3.Connection) -> dict[str, Any]:
    """Create all 9 Sightseeing tables + canonical_property_mappings and seed 30 synthetic attractions."""
    for stmt in PHASE3_6_SCHEMA_STATEMENTS:
        conn.execute(stmt)

    now = datetime.now(timezone.utc).isoformat()
    existing_att = int(conn.execute("SELECT COUNT(*) FROM attractions").fetchone()[0])

    if existing_att == 0:
        for idx, spec in enumerate(_ATTRACTIONS_SEED):
            att_id, name, dest, country, cat, lat, lon, base_price_minor, slot1, slot2 = spec
            overview = (
                f"Curated synthetic {cat.replace('_', ' ')} experience in {dest}, {country}. "
                f"Compare equivalent and upgraded multi-supplier ticket options for {name}."
            )
            itinerary = json.dumps(
                [
                    f"Check-in & digital voucher verification at {name} entrance",
                    f"Core {cat.replace('_', ' ')} showcase with optional licensed commentary",
                    "Leisure time, photo stops, and optional dining/transfer drop-off",
                ]
            )
            pickup = f"Central {dest} hotel lobby pickup available on transfer-inclusive options."
            elig = "Minimum age 6 for adventure/water options; wheelchair lanes available on standard entry."
            img = _CATEGORY_IMAGES.get(cat, "/static/img/hotel-exterior.svg")
            comp_score = round(0.78 + (idx % 5) * 0.04, 2)

            conn.execute(
                """
                INSERT INTO attractions (
                    attraction_id, name, destination, country, category, overview,
                    itinerary_json, pickup_details, eligibility_restrictions,
                    lat, lon, image_url, content_completeness, is_synthetic, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (att_id, name, dest, country, cat, overview, itinerary, pickup, elig, lat, lon, img, comp_score, now),
            )

            # Create 3 distinct commercial products per attraction:
            # P1: Standard Entry / Self-Guided (2 hrs, refundable, pay_now) — offered by 2 EQUIVALENT suppliers
            # P2: Skip-the-Line Guided Tour + Shared Transfer (4 hrs, English guide, refundable, pay_now) — offered by 2 suppliers (1 eq + 1 different payment)
            # P3: Premium VIP Full-Day + Private Transfer + Buffet Lunch (8 hrs, non-refundable, pay_now) — 1 supplier
            p1_id = f"PRD_{att_id}_STD"
            p2_id = f"PRD_{att_id}_GDT"
            p3_id = f"PRD_{att_id}_VIP"

            products = [
                (p1_id, f"{name} — Standard Entry Ticket", "standard", "adult", "standard", 120, "flexible", 0, "none", "none", 0, "none", 0, "none", '["digital_ticket"]'),
                (p2_id, f"{name} — Skip-the-Line Guided Tour with Shared Transfer", "guided_transfer", "adult", "skip_the_line", 240, slot1, 1, "shared", f"{dest} Central Hotels", 0, "none", 1, "english", '["skip_the_line","guided_walk"]'),
                (p3_id, f"{name} — Premium Full-Day VIP with Private Transfer & Lunch", "vip_all_inclusive", "adult", "premium", 480, slot1, 1, "private", f"{dest} Any Hotel", 1, "lunch", 1, "english", '["vip_lounge","private_car","buffet_lunch"]'),
            ]
            for pr in products:
                conn.execute(
                    """
                    INSERT INTO sightseeing_products (
                        product_id, attraction_id, title, experience_variant, ticket_category,
                        access_type, duration_minutes, start_time_validity,
                        transfer_included, transfer_type, pickup_area,
                        meal_included, meal_type, guided, guide_language,
                        activity_options_json, age_restriction, is_synthetic, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'all_ages', 1, ?)
                    """,
                    (pr[0], att_id, *pr[1:], now),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO sightseeing_time_slots (product_id, slot_label, start_time, capacity) VALUES (?, 'Morning Slot', ?, 30)",
                    (pr[0], slot1),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO sightseeing_time_slots (product_id, slot_label, start_time, capacity) VALUES (?, 'Afternoon Slot', ?, 25)",
                    (pr[0], slot2),
                )

            # Inclusions / Exclusions
            inc_rows = [
                (p1_id, "included", f"Standard general admission ticket to {name}"),
                (p1_id, "included", "Instant mobile QR confirmation (synthetic)"),
                (p1_id, "excluded", "Hotel pickup and drop-off transfers"),
                (p1_id, "excluded", "Food, beverages, and live tour guide"),
                (p2_id, "included", f"Skip-the-line priority entry to {name}"),
                (p2_id, "included", "English-speaking licensed tour guide"),
                (p2_id, "included", f"Shared AC round-trip hotel transfer ({dest} central zones)"),
                (p2_id, "excluded", "Lunch and personal gratuities"),
                (p3_id, "included", f"Premium VIP access to {name}"),
                (p3_id, "included", "Private AC chauffeur-driven hotel transfers"),
                (p3_id, "included", "Curated regional buffet lunch & refreshments"),
                (p3_id, "excluded", "Personal shopping and optional photography packages"),
            ]
            for pid, itype, desc in inc_rows:
                conn.execute(
                    "INSERT OR IGNORE INTO sightseeing_inclusions (product_id, item_type, description) VALUES (?, ?, ?)",
                    (pid, itype, desc),
                )

            # 5 synthetic supplier offers per attraction (150 total offers across 30 attractions):
            # - O1 & O2 are COMMERCIALLY EQUIVALENT (same P1 Standard Entry, different suppliers & prices)
            # - O3 is P2 Guided + Shared Transfer (Refundable, Pay Now)
            # - O4 is P2 Guided + Shared Transfer (Non-Refundable, Pay Later — deliberately INCOMPATIBLE with O3!)
            # - O5 is P3 Premium Full-Day VIP + Private Transfer + Lunch (8 hrs, Non-Refundable)
            spread_p1 = int(base_price_minor * 0.08)
            offers = [
                (f"SSO_{att_id}_S1", p1_id, "SUP_01", f"{name} Standard Admission Ticket", "standard", "2 hours", 120, "flexible", 0, "none", "none", 0, "none", 0, "none", 1, 24, "pay_now", base_price_minor, int(base_price_minor * 0.65), 0.94, int(base_price_minor * 0.78)),
                (f"SSO_{att_id}_S2", p1_id, "SUP_03", f"{name} General Entry Tkt (2 hrs)", "standard", "120 mins", 120, "flexible", 0, "none", "none", 0, "none", 0, "none", 1, 24, "pay_now", base_price_minor + spread_p1, int((base_price_minor + spread_p1) * 0.65), 0.91, int((base_price_minor + spread_p1) * 0.80)),
                (f"SSO_{att_id}_S3", p2_id, "SUP_04", f"{name} Skip-the-Line Guided Tour + Shared Transfer", "skip_the_line", "4 hours", 240, slot1, 1, "shared", f"{dest} Central Hotels", 0, "none", 1, "english", 1, 24, "pay_now", int(base_price_minor * 1.65), int(base_price_minor * 1.05), 0.92, int(base_price_minor * 1.28)),
                (f"SSO_{att_id}_S4", p2_id, "SUP_07", f"{name} Fast-Track Guided Tour + Shared Transfer (Non-Ref)", "skip_the_line", "4 hours", 240, slot1, 1, "shared", f"{dest} Central Hotels", 0, "none", 1, "english", 0, 0, "pay_at_property", int(base_price_minor * 1.50), int(base_price_minor * 0.98), 0.84, int(base_price_minor * 1.20)),
                (f"SSO_{att_id}_S5", p3_id, "SUP_05", f"{name} Premium VIP Full-Day + Private Transfer & Lunch", "premium", "full day", 480, slot1, 1, "private", f"{dest} Any Hotel", 1, "lunch", 1, "english", 0, 0, "pay_now", int(base_price_minor * 2.55), int(base_price_minor * 1.65), 0.95, int(base_price_minor * 1.98)),
            ]
            for off in offers:
                (
                    oid, pid, sid, title, access, dur_raw, dur_m, stv, tr_inc, tr_t, p_area,
                    m_inc, m_t, guided, glang, ref, chrs, pterms, ap, cp, rel, net_c,
                ) = off
                conn.execute(
                    """
                    INSERT INTO sightseeing_supplier_offers (
                        offer_id, product_id, attraction_id, supplier_id, supplier_title,
                        access_type, duration_raw, duration_minutes, start_time_validity,
                        transfer_included, transfer_type, pickup_area,
                        meal_included, meal_type, guided, guide_language,
                        ticket_category, age_restriction, refundable, cancel_deadline_hrs,
                        payment_terms, adult_price_minor, child_price_minor,
                        tax_rate_bps, currency, supplier_reliability, net_cost_minor,
                        available, data_label, is_synthetic, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'adult', 'all_ages', ?, ?, ?, ?, ?, 1200, 'INR', ?, ?, 1, 'SYNTHETIC_SUPPLIER_OFFER', 1, ?)
                    """,
                    (oid, pid, att_id, sid, title, access, dur_raw, dur_m, stv, tr_inc, tr_t, p_area, m_inc, m_t, guided, glang, ref, chrs, pterms, ap, cp, rel, net_c, now),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO sightseeing_inventory (offer_id, activity_date, available_units, status) VALUES (?, '2027-02-15', 25, 'available')",
                    (oid,),
                )

            # Persist consolidated match group for the 2 equivalent P1 offers
            conn.execute(
                """
                INSERT OR IGNORE INTO sightseeing_match_groups (
                    match_group_id, attraction_id, canonical_title, commercial_signature,
                    offer_ids_json, supplier_count, lowest_adult_price_minor, created_at
                ) VALUES (?, ?, ?, ?, ?, 2, ?, ?)
                """,
                (
                    f"SSG_{att_id}_STD",
                    att_id,
                    f"{name} — Standard Entry Ticket",
                    f"{att_id}|standard|none|none|self|none|120m|ref|pay_now",
                    json.dumps([f"SSO_{att_id}_S1", f"SSO_{att_id}_S2"]),
                    base_price_minor,
                    now,
                ),
            )

            # Seed one verified synthetic review for realistic rating diversity (leaving every 5th attraction unrated to test missing-rating renormalization!)
            if idx % 5 != 4:
                rating = round(4.1 + (idx % 4) * 0.22, 1)
                conn.execute(
                    """
                    INSERT INTO sightseeing_reviews (attraction_id, user_id, booking_id, rating, comment, is_verified, created_at)
                    VALUES (?, NULL, NULL, ?, ?, 1, ?)
                    """,
                    (att_id, rating, f"Well-organized synthetic experience at {name} with clear policy terms.", now),
                )

    att_cnt = int(conn.execute("SELECT COUNT(*) FROM attractions").fetchone()[0])
    off_cnt = int(conn.execute("SELECT COUNT(*) FROM sightseeing_supplier_offers").fetchone()[0])
    grp_cnt = int(conn.execute("SELECT COUNT(*) FROM sightseeing_match_groups").fetchone()[0])
    return {
        "attractions_count": att_cnt,
        "sightseeing_offers_count": off_cnt,
        "sightseeing_match_groups_count": grp_cnt,
    }
