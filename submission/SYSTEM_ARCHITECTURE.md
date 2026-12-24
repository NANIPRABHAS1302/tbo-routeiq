# TBO RouteIQ — System Architecture

**Project:** TBO RouteIQ — AI-Powered Multi-Supplier Inventory Consolidation, Product Matching & Intelligent Ranking  
**Architecture Style:** Modular Monolith (FastAPI + SQLite + Vanilla ES-Module SPA + Isolated Provider Integration Layer)

---

## 1. End-to-End Platform Architecture

```mermaid
flowchart LR
    UI["5-Role Web SPA<br/>(Guest · Agent · Owner · Admin · Executive)"] --> API["FastAPI App<br/>(100 OpenAPI Paths · RBAC · Argon2id)"]
    API --> ISM["Inventory Source Manager<br/>(SYNTHETIC | TBO_API | HYBRID)"]

    ISM -->|"SYNTHETIC / HYBRID"| SIM["16-Supplier Simulator<br/>(RPM Buckets · Circuit Breakers · Key Failover)"]
    ISM -->|"TBO_API / HYBRID (Read-Only)"| TBO["Official TBO Hotel API v2.1<br/>(CityList · CodeList · Details · Search)"]

    SIM --> RTR["LightGBM + Decaying ε-Greedy<br/>Top-K Supplier Router (16 -> 5)"]
    RTR --> MATCH["Consolidation & Matching Layer<br/>(Property ER · 14-Field Room Gate · Sightseeing Matcher)"]
    TBO --> NORM["TBO Normalizer<br/>(USD Preserved · Unknown Terms Preserved · No Auto-Book)"]
    NORM --> MATCH

    MATCH --> ENR["Content & Image Enrichment<br/>(Provenance Merge · SHA-256 + dHash)"]
    ENR --> PRC["Dynamic Occupancy Pricing<br/>(Minor Units · Child Ages · Multi-Room)"]
    PRC --> RNK["Dual Ranking Layer<br/>(Internal Conditional EV + Customer Listing Ranker)"]
    RNK --> FAIL["TTL Backup Cache & 1-Hop Failover<br/>(Revalidation · Price Consent · Idempotency · AMBIGUOUS_CHECK)"]
    FAIL --> DB[("SQLite 38 Tables<br/>(1,651 Hotels · 30 Attractions · PMS · Audit Logs)")]
```

---

## 2. Core Subsystem Breakdown

### A. Presentation Layer (`static/`)
- **Framework-free ES Modules** (`static/index.html`, `static/styles.css`, `static/app.js`, and focused controllers under `static/js/`): zero React/Webpack build friction, fast cold load, Obsidian & Crimson (`#080B12`, `#E11D48`) enterprise travel theme, responsive desktop/mobile layout, `prefers-reduced-motion` support.
- **Role-Based Views:**
  1. **Guest / Traveler:** Discover Hotels & Experiences, Date-Range Calendar, Multi-Room/Child-Age Selector, Compare Offers, Route Planner (Leaflet OSM + offline fallback), Saved Items, My Bookings, Verified Reviews, Notifications, Travel Assistant.
  2. **Travel Agent:** Everything in Guest plus expandable `16 -> K` Supplier Routing Trace, Source Mode Switcher (`SYNTHETIC` / `TBO_API` / `HYBRID_EVALUATION`), and simulated 1-hop failover checkout drawer.
  3. **Hotel Owner:** Property-isolated inventory workspace (14 operational sections: rooms, AC/Non-AC, rate plans, meal/dietary options, allocations, check-in/out, housekeeping, maintenance, dining, review responses).
  4. **Administrator:** Routing Settings (`POST /api/admin/config` with HTTP 422 validation), 16-Supplier Health & RPM Matrix, External Provider Integration Panel (live TBO Sandbox status + read-only test), Property/Room/Sightseeing/Enrichment/Ranking Inspectors, `correlation_id` Event Timeline, Account Approvals, Developer Tools.
  5. **Executive:** Strictly separated **A. Synthetic Prototype Benchmarks** (30-seed 95% CI KPIs, 7-strategy comparison, 4 ablations, Phase 3.6 price competitiveness & ranking charts, OTA Gap Matrix) and **B. Official TBO API Validation** (verified read-only coverage & latency metrics).

### B. Application & Security Layer (`src/routeiq/api.py`, `src/routeiq/auth.py`, `src/routeiq/auth_service.py`)
- **100 OpenAPI endpoints** served by FastAPI (`uvicorn routeiq.api:app --port 8000`).
- **Authentication:** `argon2-cffi` password hashing (zero plaintext storage), HttpOnly/SameSite session cookies with expiration, account approval workflow (`PENDING_APPROVAL` -> `ACTIVE` / `SUSPENDED`), optional WebAuthn passkeys / Google OAuth / Twilio SMS OTP (gracefully disabled when provider env vars are blank).
- **Authorization:** Scoped RBAC enforcement across all 5 roles plus strict owner-property isolation checks on every PMS endpoint.

### C. Official External Integration Layer (`src/routeiq/integrations/`)
- **`config.py`:** Loads `.env` safely without printing or exposing secrets; supports `TBO_HOTEL_*`, `TBO_AIR_*`, and `ROUTEIQ_DATA_SOURCE_MODE`.
- **`tbo_hotel.py`:** HTTP Basic Auth client for `api.tbotechnology.in/TBOHolidays_HotelAPI` with read-only methods (`city_list`, `hotel_code_list`, `hotel_details`, `search`). Hard-blocks transactional `Book`, `Cancel`, and `PreBook`.
- **`tbo_air.py`:** Isolated Air agency authentication verifier (`xmloutapi.tboair.com/API/V1/Authenticate/ValidateAgency`) kept cleanly separated from Hotel API state.
- **`normalizer.py`:** Maps TBO Hotel responses into RouteIQ's internal card/offer schema, preserving exact `USD` currency, cancellation rules, `payment_terms=None` (unknown), and `booking_enabled=False`.
- **`inventory_manager.py` & `service.py`:** Manages `SYNTHETIC`, `TBO_API`, and `HYBRID_EVALUATION` routing with strict no-silent-fallback guarantees in `TBO_API` mode and sanitized status/validation telemetry for Admin & Executive dashboards.

### D. Multi-Supplier Optimization & Matching Core (`src/routeiq/`)
- **Routing (`router.py`, `rate_limiter.py`, `simulator.py`):** LightGBM + bounded decaying ε-greedy contextual bandit selecting Top-5 of 16 simulated suppliers per request while respecting per-supplier RPM token buckets, failure circuit breakers, API key failover (`401`/`429`), and contractual exposure floors (`SUP_06`, `SUP_11`).
- **Consolidation & Matching (`property_matcher.py`, `dedup.py`, `sightseeing_matcher.py`):** Deterministic hard commercial & geographic gates executed prior to fuzzy/semantic similarity to guarantee zero unsafe cross-term merges.
- **Enrichment & Pricing (`content_enrichment.py`, `image_enrichment.py`, `pricing.py`):** Multi-supplier content merging, SHA-256 + perceptual dHash image deduplication, and integer minor-unit occupancy/child-age/meal/tax calculation.
- **Dual Ranking (`ranker.py`, `listing_ranker.py`):** Internal Conditional Expected Net Contribution ranker with margin-floor & price-cap guardrails + independent customer-facing Listing Ranker with transparent explanations.
- **Checkout Reliability (`cache_failover.py`):** TTL backup offer store, strict 1-hop revalidated failover, explicit `price_delta` consent prompt, `idempotency_key` deduplication, `AMBIGUOUS_CHECK` timeout reconciliation, and `correlation_id` end-to-end tracing.

### E. Persistence Layer (`src/routeiq/db.py`)
- **SQLite (`38` application tables)** storing `1,651` hotels (`70` curated synthetic India/UAE/SG properties + `1,581` curated real-world Kaggle TBO Hotels properties), `30` synthetic sightseeing attractions / `90` products / `150` supplier offers, canonical property & sightseeing match groups, hotel-owner PMS inventory/allocations/housekeeping/maintenance, bookings, notifications, reviews, RBAC accounts/sessions, and audit logs.

---

## 3. Architecture Diagram Assets

All 15 architecture & workflow diagrams are available as Mermaid source (`.mmd`), static SVG (`docs/architecture/svg/`), static PNG (`docs/architecture/png/`), animated data-flow GIFs (`docs/architecture/gifs/`), and an offline interactive HTML viewer (`docs/architecture/index.html`):

1. `01_complete_system_architecture`
2. `02_authentication_and_roles`
3. `03_official_tbo_api_integration`
4. `04_inventory_source_manager`
5. `05_supplier_routing`
6. `06_hotel_entity_resolution`
7. `07_room_matching`
8. `08_sightseeing_matching`
9. `09_content_image_enrichment`
10. `10_dynamic_pricing`
11. `11_listing_ranking`
12. `12_booking_failover`
13. `13_property_management`
14. `14_database_relationships`
15. `15_complete_customer_journey`

> **Disclosure:** Animated GIFs and `docs/architecture/index.html` are explanatory architecture simulations rather than live backend telemetry streams.
