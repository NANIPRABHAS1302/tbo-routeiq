# TBO RouteIQ — API Reference

**Base URL (Local):** `http://127.0.0.1:8000`  
**Interactive OpenAPI Docs:** `http://127.0.0.1:8000/docs`  
**Total Mounted OpenAPI Paths:** **77** (introspected directly from `routeiq.api:app`)

---

## Authentication & Authorization Model

1. **Browser Sessions (Primary):** Server-managed `HttpOnly`, `SameSite=Lax` cookie (`routeiq_session`) issued by `/api/auth/login` or `/api/auth/register`. State-changing requests validate the matching CSRF header (`X-CSRF-Token`).
2. **Scoped API Keys (Programmatic / Legacy Tests):** Optional `X-API-Key` header (`b2c`, `admin`, `executive`) preserved for automated CLI/API verification; never exposed to browser JavaScript.
3. **Validation:** All payloads validate strictly with Pydantic v2 and return structured **HTTP 422** errors on out-of-range dates, occupancy bounds, or routing config values.

---

## 1. Core RouteIQ Multi-Supplier Optimization & Search

| Methods | Path | Role Scope | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public | Health check & synthetic prototype status |
| `GET` | `/api/hotels` | Public / All | List & filter 1,651 SQLite hotels (city, state, locality, stars, AC, dietary) |
| `POST` | `/api/search` | Guest / Agent / Admin / Exec | Execute `16 → K` LightGBM + ε-greedy routing, hard-gate dedup, and EV ranking |
| `POST` | `/api/corridor-search` | Guest / Agent / Admin / Exec | Transit Corridor Stopover Search (OSRM highway polyline + offline fallback + `16 → K`) |
| `POST` | `/api/book` (`POST /book`) | Guest / Agent / Admin | Live revalidation, 1-hop failover, `price_delta` consent, `idempotency_key`, `AMBIGUOUS_CHECK` |
| `POST` | `/api/pricing/calculate` | Public / All | Authoritative minor-unit dynamic occupancy, child-age, meal, extra-bed & tax calculator |
| `GET` | `/api/metrics` (`GET /metrics`) | Public / Exec / Admin | Serve frozen single-source `data/outputs/metrics.json` (`30 seeds × 200 searches`) |
| `POST` | `/simulate` | Programmatic | Run seeded synthetic multi-supplier simulation |
| `POST` | `/rank` | Programmatic | Rank candidate supplier offers using Conditional Expected Net Contribution |

---

## 2. Authentication & Advanced Identity (`/api/auth/*`)

| Methods | Path | Status | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/auth/providers` | Active | Discover server-configured auth providers (`email_password`, `passkeys_webauthn`, `google_oidc`, `phone_otp`, `password_recovery`) |
| `POST` | `/api/auth/register` | Active | Public Guest registration (active); Agent & Owner enter `pending_approval` |
| `POST` | `/api/auth/login` | Active | Argon2id password verification; issues HttpOnly session + CSRF token (supports `remember_me`) |
| `POST` | `/api/auth/logout` | Active | Revokes active session server-side & clears cookies |
| `GET` | `/api/auth/me` | Active | Current authenticated session profile, roles, and assigned owner properties |
| `PATCH` | `/api/auth/profile` | Active | Update own profile name / phone |
| `POST` | `/api/auth/passkey/register/options` | Active | Generate WebAuthn (`py_webauthn`) passkey registration options |
| `POST` | `/api/auth/passkey/register/verify` | Active | Verify & persist WebAuthn passkey credential |
| `POST` | `/api/auth/passkey/login/options` | Active | Generate WebAuthn passkey login challenge |
| `POST` | `/api/auth/passkey/login/verify` | Active | Verify passkey assertion & issue HttpOnly session |
| `POST` | `/api/auth/otp/request` | Gated (503 if unset) | Send throttled, 5-min TTL HMAC-SHA256 SMS OTP via Twilio (`SMS_PROVIDER=twilio`) |
| `POST` | `/api/auth/otp/verify` | Gated (503 if unset) | Single-use OTP verification (guest role only; max 5 attempts) |
| `GET` | `/api/auth/google/start` | Gated (503 if unset) | Begin Google OAuth/OIDC flow via `authlib` (`GOOGLE_CLIENT_ID`/`SECRET`) |
| `GET` | `/api/auth/notifications` | Active | Legacy alias for user notifications |
| `POST` | `/api/auth/notifications/{notification_id}/read` | Active | Legacy alias to mark notification read |

---

## 3. Guest & Travel Agent Portal (`/api/guest/*`, `/api/hotels/*`)

| Methods | Path | Role Scope | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/hotels/{hotel_code}/detail` | Public / All | Full hotel detail, real owner-managed rooms, amenities, meal plans, dietary options & verified reviews |
| `POST` | `/api/guest/bookings/quote` | Guest / Agent | Authoritative occupancy-adjusted booking quote in minor units |
| `GET`, `POST` | `/api/guest/bookings` | Guest / Agent | List own bookings or create atomic direct-inventory / multi-room booking |
| `GET` | `/api/guest/bookings/{booking_ref}/receipt` | Owner of booking | Structured synthetic booking receipt with `correlation_id` & line-item breakdown |
| `GET`, `POST` | `/api/guest/reviews` | Guest / Agent | List own reviews or submit verified 6-category post-stay review |
| `GET` | `/api/guest/saved` | Guest / Agent | List saved/shortlisted hotels |
| `POST`, `DELETE` | `/api/guest/saved/{hotel_code}` | Guest / Agent | Save or unsave a hotel |

---

## 4. Persistent Notification Centre (`/api/notifications/*`)

| Methods | Path | Role Scope | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/notifications` | Authenticated | Fetch user-scoped notifications & unread count |
| `POST` | `/api/notifications/{notification_id}/read` | Owner of notification | Mark one notification read (enforces HTTP 403 cross-user isolation) |
| `POST` | `/api/notifications/read-all` | Authenticated | Mark all own notifications read |
| `GET`, `PUT` | `/api/notifications/preferences` | Authenticated | Read or save category toggles, browser push opt-in & quiet hours (`HH:MM`) |

---

## 5. RouteIQ Travel Assistant (`/api/travel-assistant/*`)

| Methods | Path | Role Scope | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/travel-assistant/destinations` | Optional / Auth | Confirmed booking destinations for signed-in user + corridor hubs + threshold defaults (`50, 25, 10, 5, 1 km`) |
| `POST` | `/api/travel-assistant/alert` | Authenticated | Record single deduplicated arrival threshold notification (never logs GPS tracks) |
| `GET` | `/api/travel-assistant/nearby` | Public / All | Nearby SQLite hotels or OSM Overpass POIs (`veg_restaurants`, `nonveg_restaurants`, `attractions`, `fuel`, `ev_charging`, `railway`, `airport`) with attribution & graceful offline fallback |

---

## 6. Hotel-Owner Management Portal (`/api/owner/*`)

All `/api/owner/*` endpoints require `hotel_owner` role and verify explicit `hotel_owners` property assignment (`HTTP 403` on cross-owner access).

| Methods | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/api/owner/dashboard` | Live SQLite dashboard KPIs (rooms, occupancy %, arrivals/departures, booking value, avg rating) |
| `GET`, `POST` | `/api/owner/properties` | List assigned properties or submit a new synthetic property for admin approval |
| `GET`, `POST` | `/api/owner/rooms` | List or create physical rooms (prevents duplicate room numbers within a property) |
| `PATCH` | `/api/owner/rooms/{room_id}` | Update room attributes, capacity, amenities, price, or physical condition |
| `POST` | `/api/owner/rooms/{room_id}/deactivate` | Soft-deactivate room without deleting historical bookings |
| `GET` | `/api/owner/bookings` | List reservations for assigned properties |
| `PATCH` | `/api/owner/bookings/{booking_id}/status` | Transition booking (`confirmed → checked_in → checked_out → auto housekeeping`, `cancelled`, `no_show`) |
| `POST` | `/api/owner/allocations` | Transactional `BEGIN IMMEDIATE` manual/automatic room allocation with `[check_in, check_out)` overlap check |
| `GET` | `/api/owner/calendar` | Date-range availability calendar matrix across rooms, allocations, and maintenance blocks |
| `GET` | `/api/owner/housekeeping` | List housekeeping tasks |
| `PATCH` | `/api/owner/housekeeping/{task_id}` | Complete / inspect housekeeping task and restore room to `clean_ready` |
| `GET`, `POST` | `/api/owner/maintenance` | List or create maintenance request + optional `room_blocks` (protects existing confirmed bookings) |
| `PATCH` | `/api/owner/maintenance/{req_id}` | Advance maintenance status (`Reported → Assigned → In Progress → Inspection → Resolved`) |
| `GET` | `/api/owner/dining` | Fetch meal plans and dietary options |
| `PUT` | `/api/owner/dining/meal-plans` | Upsert RO/BB/HB/FB/AI meal plan tariffs in minor units |
| `PUT` | `/api/owner/dining/dietary` | Upsert vegetarian, non-vegetarian, vegan, Jain availability |
| `GET` | `/api/owner/pricing` | Fetch rate plans & category base prices |
| `POST` | `/api/owner/pricing/rate-plans` | Create commercial rate plan |
| `GET`, `PUT` | `/api/owner/pricing-rules` | Read or update category occupancy pricing rules (included adults, extra adult, child age bands, extra beds, tax bps) |
| `GET` | `/api/owner/reviews` | List verified guest reviews for assigned properties |
| `POST` | `/api/owner/reviews/{review_id}/respond` | Publish owner response (guest numeric scores remain immutable) |
| `GET` | `/api/owner/reports` | Aggregated occupancy, revenue & operations summary from SQLite |

---

## 7. Operations & Administration (`/api/ops/*`, `/api/admin/*`)

| Methods | Path | Role Scope | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/ops/suppliers` | Admin / Exec | Live 16-supplier RPM quota, throttle count, latency, circuit state, contract floor & masked API key health |
| `GET` | `/api/ops/events` (`/api/ops/audit-log`) | Admin / Exec | Checkout & failover audit events filterable by `correlation_id` |
| `POST` | `/api/ops/simulate-fault` | Admin | Synthetic demo fault injector (`normal`, `primary_fail_backup_ok`, `backup_price_jump`, `backup_unavailable`, `ambiguous_timeout`, `duplicate_retry`, `reset`) |
| `GET`, `POST`, `PUT` | `/api/admin/config` | Admin (`GET` also Exec) | Read or update live routing guardrails (`top_k`, `epsilon`, `circuit_breaker_threshold`, `cache_ttl_seconds`); rejects invalid ranges with HTTP 422 |
| `GET`, `POST` | `/api/admin/users` | Admin | List accounts or provision privileged/demo users |
| `PATCH` | `/api/admin/users/{user_id}/status` | Admin | Approve (`active`), suspend, or reject accounts |
| `GET` | `/api/admin/properties` | Admin | List properties for governance & approval |
| `PATCH` | `/api/admin/properties/{hotel_code}/approval` | Admin | Approve or reject owner-submitted properties |
| `POST` | `/api/admin/owner-assignments` | Admin | Assign an approved hotel owner to a synthetic property |
| `GET` | `/api/admin/bookings` | Admin | Global booking oversight |
| `GET` | `/api/admin/maintenance` | Admin | Cross-property maintenance overview |
| `GET` | `/api/admin/reviews` | Admin | Review moderation queue |
| `PATCH` | `/api/admin/reviews/{review_id}/moderate` | Admin | Approve or hide guest reviews |
| `GET` | `/api/admin/audit-logs` | Admin | Security, RBAC, and operational audit trail |
