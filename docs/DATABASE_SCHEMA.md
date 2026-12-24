# TBO RouteIQ — Database Schema

**Engine:** SQLite 3 (`routeiq.db`, git-ignored) with `PRAGMA foreign_keys = ON` and WAL journaling.  
**Migrations:** Additive, idempotent schema migrations in `src/routeiq/migrations.py` verified on both existing databases and fresh isolated test databases.  
**Table Count:** **28 application tables** (`29` entries in `sqlite_master` including SQLite's internal `sqlite_sequence`).  
**Catalog Size:** **1,651 hotel records** (`70` deterministic synthetic seeded hotels + `1,581` curated Kaggle TBO hotels).

---

## 1. Security & Integrity Invariants

- **Property-Level Owner Isolation:** Every `/api/owner/*` endpoint resolves ownership strictly from `hotel_owners` (`user_id = session.user_id AND hotel_code = ? AND approval_status = 'approved'`). Client-supplied owner IDs are never trusted.
- **Transactional Room Allocation:** All room allocations and multi-room reservations execute inside `BEGIN IMMEDIATE` transactions with strict `[check_in, check_out)` date overlap checks against both `room_allocations` and active `room_blocks`.
- **Minor-Unit Monetary Precision:** All prices, meal tariffs, extra-adult/child surcharges, taxes, fees, and booking totals are stored strictly as integer minor units (`*_minor`, e.g., INR paise).
- **Duplicate Prevention:** `bookings.idempotency_key` (`UNIQUE`), `rooms(hotel_code, room_number)` (`UNIQUE`), `notifications(user_id, dedup_key)` (`UNIQUE`), and `guest_reviews(booking_id)` (`UNIQUE`).
- **Synthetic Provenance Separation:** `is_synthetic` and `data_source` flags prevent synthetic owner demo accounts from claiming ownership of real Kaggle hotel records.

---

## 2. Complete Table Inventory (28 Application Tables)

### A. Hotel Catalog (1 Table)
| Table | Primary / Unique Keys | Key Columns | Purpose |
| :--- | :--- | :--- | :--- |
| `hotels` | `PK(hotel_code)` | `hotel_name`, `city_name`, `state`, `mandal_locality`, `country_name`, `star_rating`, `facilities_json`, `nearby_attractions`, `address`, `lat`, `lon`, `description`, `data_source`, `approval_status` | 1,651 searchable hotels (70 seeded + 1,581 curated Kaggle) |

### B. Identity, RBAC & Advanced Authentication (8 Tables)
| Table | Primary / Unique Keys | Key Columns | Purpose |
| :--- | :--- | :--- | :--- |
| `users` | `PK(id)`, `UNIQUE(email)` | `full_name`, `password_hash` (Argon2id), `account_status`, `phone`, `phone_country_code`, `phone_verified`, `google_sub`, `is_synthetic`, `created_at`, `updated_at` | User accounts across all 5 roles |
| `roles` | `PK(id)`, `UNIQUE(name)` | `name` (`guest`, `travel_agent`, `hotel_owner`, `admin`, `executive`), `description` | Canonical RBAC roles |
| `user_roles` | `PK(user_id, role_id)` | `assigned_by`, `assigned_at` | Many-to-many role assignments |
| `sessions` | `PK(session_hash)` | `user_id`, `csrf_token`, `expires_at`, `revoked_at`, `user_agent`, `ip_address`, `created_at` | Server-managed HttpOnly session store |
| `hotel_owners` | `PK(id)`, `UNIQUE(user_id, hotel_code)` | `approval_status`, `approved_by`, `is_synthetic`, `created_at` | Property-level owner authorization map |
| `phone_otps` | `PK(id)` | `phone_e164`, `otp_hash` (HMAC-SHA256), `purpose`, `expires_at`, `attempts`, `max_attempts`, `used_at`, `created_at` | Short-TTL, single-use, throttled OTP store |
| `passkey_credentials` | `PK(id)`, `UNIQUE(credential_id)` | `user_id`, `public_key_b64`, `sign_count`, `device_name`, `transports_json`, `created_at`, `last_used_at` | Registered WebAuthn passkeys |
| `webauthn_challenges` | `PK(challenge_id)` | `user_id`, `challenge_b64`, `flow`, `expires_at`, `used_at`, `created_at` | Single-use WebAuthn registration/login challenges |

### C. Property Inventory, Rooms & Pricing (6 Tables)
| Table | Primary / Unique Keys | Key Columns | Purpose |
| :--- | :--- | :--- | :--- |
| `room_types` | `PK(id)` | `hotel_code`, `name`, `category`, `ac_type`, `bed_type`, `max_adults`, `max_children`, `max_occupancy`, `base_price_minor`, `currency`, `description`, `is_active` | Owner-managed room templates |
| `rooms` | `PK(id)`, `UNIQUE(hotel_code, room_number)` | `room_type_id`, `floor`, `category`, `ac_type`, `bed_type`, `max_adults`, `max_children`, `max_occupancy`, `base_price_minor`, `wifi`, `television`, `bathroom_type`, `accessible`, `balcony`, `smoking_policy`, `room_service`, `room_condition`, `is_active` | Individual physical rooms (soft-deactivatable) |
| `room_amenities` | `PK(id)` | `room_id`, `amenity_key`, `amenity_label`, `available` | Normalized room amenity attributes |
| `rate_plans` | `PK(id)` | `hotel_code`, `room_type_id`, `name`, `meal_plan_code`, `refundable`, `cancel_deadline_hrs`, `payment_terms`, `price_modifier_minor`, `tax_rate_bps`, `currency`, `is_active` | Commercial rate plans & cancellation policies |
| `room_pricing_rules` | `PK(id)`, `UNIQUE(hotel_code, category)` | `included_adults`, `max_adults`, `max_children`, `max_occupancy`, `extra_adult_charge_minor`, `complimentary_child_max_age`, `child_age_bands_json`, `extra_bed_available`, `extra_bed_rate_minor`, `tax_rate_bps`, `mandatory_fee_minor` | Dynamic occupancy & child-age pricing rules |
| `room_blocks` | `PK(id)` | `hotel_code`, `room_id`, `maintenance_request_id`, `reason`, `start_date`, `end_date`, `status`, `created_by` | Date-range maintenance/inventory holds |

### D. Food & Dining (2 Tables)
| Table | Primary / Unique Keys | Key Columns | Purpose |
| :--- | :--- | :--- | :--- |
| `meal_plans` | `PK(id)`, `UNIQUE(hotel_code, plan_code)` | `plan_name`, `breakfast_price_minor`, `lunch_price_minor`, `dinner_price_minor`, `currency`, `restaurant_hours`, `room_service_available`, `is_active` | Owner-managed RO/BB/HB/FB/AI meal tariffs |
| `dietary_options` | `PK(id)`, `UNIQUE(hotel_code, diet_type)` | `label`, `is_available`, `notes` | Veg, Non-Veg, Vegan, Jain dietary availability |

### E. Bookings, Allocation, Housekeeping & Maintenance (5 Tables)
| Table | Primary / Unique Keys | Key Columns | Purpose |
| :--- | :--- | :--- | :--- |
| `bookings` | `PK(id)`, `UNIQUE(booking_ref)`, `UNIQUE(idempotency_key)` | `correlation_id`, `user_id`, `hotel_code`, `source_type`, `inventory_mapped`, `supplier_id`, `guest_name`, `guest_email`, `check_in`, `check_out`, `adults`, `children`, `rooms_count`, `meal_plan_code`, `dietary_preference`, `room_subtotal_minor`, `extra_adult_minor`, `child_charges_minor`, `meal_total_minor`, `extras_minor`, `tax_minor`, `fees_minor`, `total_minor`, `currency`, `status`, `price_delta_minor`, `revalidated_at`, `children_ages_json`, `room_guests_json` | Authoritative direct & external bookings |
| `booking_rooms` | `PK(id)` | `booking_id`, `room_id`, `room_type_id`, `requested_category`, `requires_ac`, `adults`, `children`, `nightly_rate_minor`, `status` | Per-room line items for single & multi-room stays |
| `room_allocations` | `PK(id)` | `booking_id`, `room_id`, `hotel_code`, `check_in`, `check_out`, `allocation_mode`, `allocated_by`, `status` | Active physical room assignments (`[check_in, check_out)`) |
| `housekeeping_tasks` | `PK(id)` | `hotel_code`, `room_id`, `booking_id`, `task_type`, `status`, `assigned_to`, `completed_by`, `inspected_by`, `notes` | Auto-created post-checkout cleaning & inspection |
| `maintenance_requests` | `PK(id)` | `hotel_code`, `room_id`, `category`, `title`, `description`, `priority`, `status`, `reported_by`, `assigned_to`, `start_date`, `end_date` | Maintenance workflow (`Reported → Resolved`) |

### F. Guest Engagement, Notifications & Governance (6 Tables)
| Table | Primary / Unique Keys | Key Columns | Purpose |
| :--- | :--- | :--- | :--- |
| `saved_hotels` | `PK(user_id, hotel_code)` | `created_at` | User-scoped saved/shortlisted hotels |
| `guest_reviews` | `PK(id)`, `UNIQUE(booking_id)` | `hotel_code`, `user_id`, `cleanliness`, `staff`, `food`, `comfort`, `location`, `value_for_money`, `overall_rating`, `comment`, `moderation_status`, `moderated_by` | Verified-stay 6-category reviews |
| `review_responses` | `PK(id)`, `UNIQUE(review_id)` | `hotel_code`, `owner_user_id`, `response_text` | Owner replies (cannot alter guest scores) |
| `notifications` | `PK(id)`, `UNIQUE(user_id, dedup_key)` | `category`, `title`, `message`, `is_read`, `created_at` | Persistent user-scoped alerts with deduplication |
| `notification_preferences` | `PK(user_id)` | `booking_alerts`, `price_alerts`, `checkin_reminders`, `travel_alerts`, `owner_alerts`, `review_reminders`, `browser_push_enabled`, `quiet_hours_enabled`, `quiet_start`, `quiet_end` | Per-user alert preferences & quiet hours |
| `audit_logs` | `PK(id)` | `actor_user_id`, `actor_role`, `action`, `resource_type`, `resource_id`, `correlation_id`, `details_json`, `created_at` | Immutable security, booking, & governance audit trail |
