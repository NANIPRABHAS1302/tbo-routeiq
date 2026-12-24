# TBO RouteIQ — AI-Powered Multi-Supplier Inventory Consolidation, Product Matching & Intelligent Ranking

> **Tagline:** *One Inventory. Smarter Matching. Better Booking Decisions.*  
> **VoyageHack 4.0 · Round 2 Submission · Track: Multi-Supplier Optimization (Hotels & Sightseeing)**  
> **Team:** Catch Me If You Can — **P. Lakshmi Narasimha Reddy** & **Chegireddy Pravallika Reddy**  
> **Important Disclosure:** All routing, latency, profit, matching, enrichment, ranking, and sightseeing figures come strictly from our reproducible **SYNTHETIC_PROTOTYPE_BENCHMARK** (`30 seeds × 200 searches`) and **SYNTHETIC_PHASE_3_6_EVALUATION** datasets. They are **not** TBO.com production metrics or live supplier contracts.

---

## 1. Introduction

**TBO RouteIQ** is an AI-powered **Multi-Supplier Inventory Consolidation, Product Matching & Intelligent Ranking** platform engineered for B2B travel wholesalers and hospitality marketplaces integrating inventory across **Hotels** and **Sightseeing**. Rather than broadcasting every search to all upstream suppliers, listing duplicate properties/attractions, merging incompatible commercial policies, or dropping checkouts on supplier failures, RouteIQ delivers:

1. **Canonical Entity Resolution & Content/Image Enrichment:** Dedicated hotel identity matching (`property_matcher.py` → `MATCHED` / `REVIEW_REQUIRED` / `DISTINCT`, P=1.00 / R=1.00 / F1=1.00), provenance-tracked property content consolidation (`content_enrichment.py`, `+25.0 pp` completeness from `70.8% → 95.8%`), and Pillow exact SHA-256 + perceptual dHash image deduplication (`image_enrichment.py`).
2. **Commercially Safe Product Matching (Hotels + Sightseeing):** 14-core + 6-extended field commercial room gate (`dedup.py`, **0/638 false merges**) and a dedicated two-stage Sightseeing matcher (`sightseeing_matcher.py`, P=1.00 / R=1.00 / F1=1.00 across `30` synthetic attractions / `150` supplier offers spanning `5` destinations and all `9` categories).
3. **Two-Stage Intelligent Ranking & Multi-Supplier Routing (`16 → 4–5`):** Preserves Stage 1 supplier-level LightGBM + bounded/decaying $\varepsilon$-greedy routing and Conditional Expected Net Contribution ranking (`ranker.py`), paired with Stage 2 transparent Customer-Facing Listing Ranking (`listing_ranker.py`, independent **NDCG@10 = `0.9061`**, **Precision@5 = `0.9450`**) and Same-Product Supplier Comparison.
4. **Revalidated 1-Hop Failover & Supporting Operations Capabilities:** TTL backup cache with live revalidation, explicit `price_delta` consent, strict `idempotency_key`, `AMBIGUOUS_CHECK`, plus supporting hotel-owner inventory management (`14` modules), dynamic minor-unit occupancy pricing, transit corridor stopover search, and optional travel assistance backed by **38 SQLite application tables** and **`1,651` hotels** + **`30` attractions**.

> **Official Requirement Mapping & Phase 3.6 Technical Docs:**  
> [Official Requirement Mapping](docs/OFFICIAL_REQUIREMENT_MAPPING.md) · [Hotel Entity Resolution](docs/HOTEL_ENTITY_RESOLUTION.md) · [Sightseeing Optimization](docs/SIGHTSEEING_OPTIMIZATION.md) · [Content & Image Enrichment](docs/CONTENT_ENRICHMENT.md) · [Two-Stage Listing Ranking](docs/LISTING_RANKING.md) · [Price Competitiveness & Regret](docs/PRICE_COMPETITIVENESS.md) · [Phase 3.6 Verification](docs/PHASE_3_6_VERIFICATION.md)

---

## 2. Business Problem

B2B hotel aggregators and OTAs operating across 16+ upstream wholesalers face five chronic structural failures:

- **Unbounded Fan-Out & Look-to-Book (L2B) Pressure:** Querying every supplier on every search inflates supplier API volume (`53.73:1` unthrottled supplier L2B in our simulator), triggers supplier `429` throttling (`23.5` mean throttled calls per 200-search run under `all_suppliers`), and pushes search tail latency to `1,523.5 ms` p95.
- **Unsafe Commercial Room Merges:** Pure embedding similarity frequently merges `"Deluxe Non-Refundable Room Only"` with `"Deluxe Refundable Breakfast Included"` or `"Sea View"` with `"City View"`, creating costly B2B agency disputes and margin erosion.
- **Price-Only Ranking Traps:** Sorting purely by headline price promotes unreliable suppliers with high checkout failure rates and weak net margins (`price_only_ranker` drops realised synthetic profit to `₹8,933.0 / 1k` vs. `₹11,655.4 / 1k` for `routeiq_decaying_eps`).
- **Checkout Drop-Offs & Double-Charges:** When a primary supplier fails or times out ambiguously during checkout, naive retries cause duplicate bookings while blind fallbacks silently overcharge agents.
- **Fragmented Property & Traveler Workflows:** Direct property inventory, room occupancy/child-age pricing, post-checkout housekeeping, and traveler arrival readiness are often disconnected from booking orchestration.

---

## 3. Proposed Solution

TBO RouteIQ addresses these problems inside a single cohesive **FastAPI + SQLite + Vanilla ES-Module** architecture:

- **Ask Only the Suppliers Worth Asking:** Routes each search to the top `4–5` of `16` eligible suppliers using empirical warm-up priors, online contextual bandit adaptation, RPM token buckets, failure circuit breakers, and guaranteed minimum exposure floors (`SUP_06` $\ge 12\%$, `SUP_11` $\ge 8\%$).
- **Never Merge Incompatible Rooms:** Enforces hard commercial equivalence and explicit negation/view/unknown guards before text similarity scoring.
- **Rank by Conditional Expected Net Contribution:** Optimizes realised booking profit under configurable margin-floor and customer price-cap guardrails, keeping the premium penalty strictly in `rank_score` rather than distorting reported EV.
- **Recover Safely on Failure:** Never auto-confirms from cache; revalidates live backup rates in at most 1 hop, pauses for explicit `price_delta` consent on repricing, enforces `idempotency_key`, and halts retries with `AMBIGUOUS_CHECK` on ambiguous timeouts.
- **End-to-End Synchronized Multi-Role Platform:** Connects Guest & Travel Agent booking (including Transit Corridor Stopover Search and Travel Assistant) with Hotel Owner inventory/allocation/dining/maintenance, Admin governance, and Executive 30-seed benchmark analytics.

---

## 4. System Architecture

```mermaid
flowchart LR
    START([Client Browser / API Caller]) --> UI["5-Role Web UI (HTML5 / Vanilla ES Modules / Leaflet / Chart.js)"]
    UI --> API["FastAPI Gateway (src/routeiq/api.py)<br/>HttpOnly Sessions · CSRF · Scoped RBAC · Pydantic HTTP 422"]
    API --> CORE{"Request Domain?"}
    CORE -->|Hotel Search / Corridor| RTR["LightGBM + Bounded/Decaying ε-Greedy Router<br/>(router.py · Top 4–5 of 16)"]
    RTR --> RL["RPM Token Buckets & Circuit Breakers<br/>(rate_limiter.py · 401/429 Key Failover)"]
    RTR --> DEDUP["14-Field + payment_terms Hard Gate<br/>+ Negation/View/Unknown Guard (dedup.py)"]
    DEDUP --> RANK["Conditional EV Ranker (ranker.py)<br/>Margin Floor & Price-Cap Guardrails"]
    RANK --> CACHE["TTL Backup Cache & 1-Hop Revalidated Failover<br/>(cache_failover.py · idempotency · AMBIGUOUS_CHECK)"]
    CORE -->|Direct PMS / Owner / Auth| PMS["Transactional SQLite PMS (28 App Tables)<br/>BEGIN IMMEDIATE · Minor-Unit Pricing · Notifications"]
    CACHE --> OBS["Correlation-ID Audit Log & 30-Seed Telemetry<br/>(metrics.py -> data/outputs/metrics.json)"]
    PMS --> OBS
    OBS --> DONE([Verified Response & UI State])
```

Full architectural breakdowns and all 12 Mermaid diagrams are documented in [docs/SYSTEM_ARCHITECTURE.md](docs/SYSTEM_ARCHITECTURE.md) and stored as `.mmd` sources under [docs/architecture/](docs/architecture/).

---

## 5. Animated Workflows

We provide **12 animated explanatory architecture GIFs** under [docs/architecture/gifs/](docs/architecture/gifs/) plus a standalone offline interactive viewer at [docs/architecture/index.html](docs/architecture/index.html) (supporting diagram selection, play/pause, step-forward, speed control, zoom, fullscreen, and per-step captions).

> **Explanatory Note:** These animations are visual simulations of the implemented software architecture and decision branches—they do **not** represent live production backend telemetry.

| System Architecture Overview | Multi-Supplier Routing (16 → K) |
| :---: | :---: |
| ![System Architecture](docs/architecture/gifs/01_system_architecture.gif) | ![Supplier Routing](docs/architecture/gifs/03_supplier_routing.gif) |

| Commercially Safe Room Matching | 1-Hop Revalidated Failover & Idempotency |
| :---: | :---: |
| ![Room Deduplication](docs/architecture/gifs/04_room_deduplication.gif) | ![Booking Failover](docs/architecture/gifs/06_booking_failover.gif) |

All 12 animated GIFs and Mermaid sources:
- `01_system_architecture` · [MMD](docs/architecture/01_system_architecture.mmd) · [GIF](docs/architecture/gifs/01_system_architecture.gif)
- `02_authentication_rbac` · [MMD](docs/architecture/02_authentication_rbac.mmd) · [GIF](docs/architecture/gifs/02_authentication_rbac.gif)
- `03_supplier_routing` · [MMD](docs/architecture/03_supplier_routing.mmd) · [GIF](docs/architecture/gifs/03_supplier_routing.gif)
- `04_room_deduplication` · [MMD](docs/architecture/04_room_deduplication.mmd) · [GIF](docs/architecture/gifs/04_room_deduplication.gif)
- `05_dynamic_pricing` · [MMD](docs/architecture/05_dynamic_pricing.mmd) · [GIF](docs/architecture/gifs/05_dynamic_pricing.gif)
- `06_booking_failover` · [MMD](docs/architecture/06_booking_failover.mmd) · [GIF](docs/architecture/gifs/06_booking_failover.gif)
- `07_hotel_owner_management` · [MMD](docs/architecture/07_hotel_owner_management.mmd) · [GIF](docs/architecture/gifs/07_hotel_owner_management.gif)
- `08_database_relationships` · [MMD](docs/architecture/08_database_relationships.mmd) · [GIF](docs/architecture/gifs/08_database_relationships.gif)
- `09_notification_workflow` · [MMD](docs/architecture/09_notification_workflow.mmd) · [GIF](docs/architecture/gifs/09_notification_workflow.gif)
- `10_travel_assistant` · [MMD](docs/architecture/10_travel_assistant.mmd) · [GIF](docs/architecture/gifs/10_travel_assistant.gif)
- `11_benchmark_pipeline` · [MMD](docs/architecture/11_benchmark_pipeline.mmd) · [GIF](docs/architecture/gifs/11_benchmark_pipeline.gif)
- `12_complete_user_journey` · [MMD](docs/architecture/12_complete_user_journey.mmd) · [GIF](docs/architecture/gifs/12_complete_user_journey.gif)

---

## 6. Multi-Supplier Optimization

Implemented in `src/routeiq/router.py`, `src/routeiq/rate_limiter.py`, `src/routeiq/auth.py`, and `src/routeiq/ranker.py`:

- **Pre-Routing Eligibility Filters:** Excludes suppliers whose circuit breaker is open (cooldown triggered after consecutive failures) or whose per-supplier RPM token bucket is exhausted. Throttled calls are tracked strictly separately from calls saved.
- **Contractual Exposure Floors:** Guarantees contracted minimum traffic shares (e.g., `SUP_06` $\ge 12\%$, `SUP_11` $\ge 8\%$) by reserving slots when trailing share dips below floor.
- **Resilient Supplier Key Failover:** Automatic `primary → secondary` supplier API key rotation on simulated HTTP `401` / `429` responses with masked operational telemetry (`auth.py`).
- **Structured Decision Trace:** Every search emits exact reason codes (`selected_lgbm_exploit`, `selected_epsilon_explore`, `selected_contract_floor`, `excluded_circuit_open`, `excluded_rpm_throttled`, `excluded_below_topk`).
- **Conditional Expected Net Contribution Ranking (`ranker.py`):**

$$\text{Score} = P_{\text{book}} \cdot \Bigl((1 - p_{\text{fail}})\cdot(\text{sell\_price} - \text{net\_cost} - \text{fees} - \text{cancel\_loss}) - p_{\text{fail}} \cdot \text{failure\_cost}\Bigr)$$

When `sell_price` exceeds `anchor_price * max_premium_ratio`, an optional soft penalty reduces `rank_score` for ordering while keeping reported `expected_net_contribution` strictly uncontaminated. Failure cost applies **only** conditionally when a booking is attempted—never to unbooked searches.

---

## 7. Machine Learning Models

- **LightGBM Contextual Utility Estimator (`router.py`):** Trains/updates a LightGBM regressor (with deterministic empirical prior warm-up fallback when sample count is small) predicting supplier reward per search context (hotel tier, stay horizon, guest party size, trailing reliability, and latency profile).
- **Combinatorial Bounded / Decaying $\varepsilon$-Greedy Exploration:** Supports both fixed $\varepsilon = 0.12$ (`routeiq_full`) and decaying $\varepsilon_t = \max(0.03,\; 0.20 \cdot \gamma^t)$ (`routeiq_decaying_eps`) to adapt under supplier drift while avoiding unnecessary exploration waste in steady state.
- **Semantic Room Similarity (`dedup.py`):** Supports ONNX INT8 MiniLM embeddings when locally cached, paired with a deterministic character/token TF-IDF cosine fallback so offline execution is 100% reproducible.

---

## 8. Commercial Room Matching

Implemented in `src/routeiq/dedup.py`. Two supplier offers $(a, b)$ are merged if and only if **all three conditions** hold:

$$D(a, b) = 1 \iff H(a, b) = 1 \;\land\; N(a, b) = 0 \;\land\; \operatorname{sim}(a, b) \ge \tau$$

1. **Hard Commercial Compatibility Gate $H(a, b) = 1$:** Requires exact match across 15 commercial fields—`hotel_id`, `check_in`, `check_out`, `adults`, `children_ages`, `meal_plan`, `refundable`, `cancel_deadline_hrs`, `bed_type`, `view`, `smoking`, `accessible`, `currency`, `tax_inclusive`, and `payment_terms`—plus explicit rejection of `unknown` / missing commercial states so unknown values never silently merge with known values.
2. **Adversarial Near-Miss & Negation Guard $N(a, b) = 0$:** Rejects negation traps (`"non-refundable"` vs. `"refundable"`, `"no breakfast"` vs. `"breakfast"`, `"non-smoking"` vs. `"smoking"`) and room-tier/view conflicts (`"sea view"` vs. `"garden view"`, `"club suite"` vs. `"standard"`).
3. **Semantic Similarity $\operatorname{sim}(a, b) \ge \tau$:** Applied **strictly after** $H(a,b)=1 \land N(a,b)=0$.

**Verified Safety Results:** `0` false merges across `580` Phase 1 synthetic pairs (`100%` precision, `100%` recall) and `0` false merges across `58` independent Step 2 holdout pairs (`100%` precision, `100%` recall).

---

## 9. Dynamic Occupancy Pricing

Implemented in `src/routeiq/pricing.py` and wired into `/api/pricing/calculate`, `/api/guest/bookings/quote`, `/api/guest/bookings`, and `/api/owner/pricing-rules`:

- **Authoritative Integer Minor Units:** All monetary calculations execute strictly in minor units (e.g., INR paise) on the backend; client-supplied totals are never trusted.
- **Property-Specific Rules (`room_pricing_rules`):** Configurable `included_adults`, `max_adults`, `max_children`, `max_occupancy`, `extra_adult_charge_minor`, `complimentary_child_max_age`, `child_age_bands_json`, `extra_bed_available`, `extra_bed_rate_minor`, `tax_rate_bps`, and `mandatory_fee_minor`.
- **No Double-Charging Guard:** Explicit `supplier_quote_includes_occupancy` and `supplier_quote_includes_meal` flags guarantee upstream supplier quotes are never double-charged for occupancy or meal inclusions.
- **Multi-Room Guest Distribution & Atomic Allocation:** Supports `1–30` adults, `0–15` children (with per-child ages `0–17`), and `1–10` rooms with per-room capacity validation and atomic `BEGIN IMMEDIATE` multi-room SQLite allocation.

---

## 10. Booking Revalidation and Failover

Implemented in `src/routeiq/cache_failover.py`:

- **TTL Backup Cache:** Stores offer fingerprints and policy snapshots with bounded TTL; **never auto-confirms from cache**.
- **Live Revalidation & Price-Change Consent:** Revalidates live supplier price before confirming. If the price changes beyond tolerance (`price_delta > 0`), booking pauses in `PRICE_CONSENT_REQUIRED` until the agent explicitly consents.
- **Strict 1-Hop Failover:** On primary supplier failure, attempts at most one live-revalidated compatible backup offer. Handles backup failure, backup repricing (consent required), and backup ambiguous timeout cleanly.
- **Strict Idempotency & Ambiguous Timeout Safety:** Deduplicates retries by `idempotency_key` (preventing double-bookings) and returns `AMBIGUOUS_CHECK` on ambiguous primary or backup timeouts so callers reconcile status rather than creating a second booking.
- **End-to-End `correlation_id`:** Every booking transition attaches a `correlation_id` visible in both the Agent/Guest receipt and the Admin Operations Event Timeline.

---

## 11. Five-Role Web Application

Served directly by FastAPI at `http://127.0.0.1:8000/` using an **Obsidian & Crimson** enterprise design system (`static/index.html`, `static/styles.css`, `static/js/*.js`) with zero React/Docker overhead:

| Role | Primary Capabilities |
| :--- | :--- |
| **Guest** | Home, Explore Hotels (dual-month calendar, unified occupancy selector, 15+ filters, Leaflet Map View), Transit Route Planner (4 highway corridors via OSRM + offline fallback), Travel Assistant, Saved Hotels, My Bookings + printable receipt, Verified Reviews, Notification Centre, Profile |
| **Travel Agent** | All Guest booking tools plus expandable **16 → K Supplier Routing Trace**, side-by-side room comparison, and 1-hop failover checkout with `price_delta` consent & `idempotency_key` |
| **Hotel Owner** | Full 14-module authenticated property console isolated strictly to approved assigned properties (`hotel_owners`) |
| **Administrator** | User approval/suspension, property & owner assignment, review moderation, live Routing Settings (`POST /api/admin/config` with HTTP 422), 16-Supplier Health & RPM Matrix, Failure Simulator, and `correlation_id` Audit Timeline |
| **Executive** | Read-only Business Analytics hub rendering live `data/outputs/metrics.json` 4-pillar KPIs, Chart.js strategy/ablation comparisons, 16-supplier performance heatmap, OTA gap matrix, and 4-phase rollout roadmap |

---

## 12. Hotel-Owner Management

Owners authenticate into a dedicated 14-module sidebar (`Dashboard`, `My Properties`, `Room Management`, `Room Allocation`, `Bookings`, `Availability Calendar`, `Housekeeping`, `Maintenance`, `Food & Dining`, `Pricing`, `Guest Reviews`, `Reports`, `Settings`, `Logout`):

- **Database-Driven Dashboard KPIs:** Total rooms, available rooms, occupied rooms, reserved rooms, maintenance blocks, today's arrivals/departures, occupancy %, recorded booking value, and average verified guest rating—all computed directly from SQLite tables.
- **Room Inventory & Transactional Allocation:** Manage room number, floor, category, AC/Non-AC, bed type, occupancy limits, amenities, and physical condition (`clean_ready`, `dirty`, `maintenance`, `out_of_service`) separately from date-based availability. `BEGIN IMMEDIATE` overlap checks enforce `[check_in, check_out)` exclusivity and prevent concurrent double-allocation.
- **Maintenance & Automated Post-Checkout Housekeeping:** Maintenance blocks exclude rooms from allocation without silently invalidating confirmed bookings; checking out a guest automatically creates a housekeeping task that restores `clean_ready` upon inspection.
- **Food, Dining & Occupancy Pricing:** Manage meal plans (`RO`, `BB`, `HB`, `FB`, `AI`), dietary options (`veg`, `non_veg`, `vegan`, `jain`), and category-specific occupancy/child-age pricing rules (`room_pricing_rules`).

---

## 13. Travel Assistant

Implemented in `src/routeiq/travel_assistant_routes.py` and `static/js/travel-assistant.js`:

- **Optional On-Device Proximity Monitoring:** Uses browser Geolocation API **only** after explicit click and permission grant; never stores continuous GPS tracks on the server.
- **Honest Haversine Straight-Line Distance:** Clearly labeled as straight-line geographical distance (`km`), never misrepresented as road distance or driving time.
- **Threshold Deduplication & Hysteresis:** Fires single deduplicated alerts at `50 km`, `25 km`, `10 km`, `5 km`, and `1 km` per journey (persisted via `UNIQUE(user_id, dedup_key)` in `notifications`) and stops cleanly on arrival, user stop, logout, or permission denial.
- **Simulated Journey Mode (Demo):** Clearly badged `SIMULATED JOURNEY (DEMO)` for offline presentations, distinct from real GPS.
- **Nearby Recommendations:** Queries SQLite for nearby hotels and OpenStreetMap Overpass API (with attribution and graceful unavailable/offline states—never fabricating POIs) for vegetarian/non-vegetarian restaurants, attractions, fuel, EV charging, railway stations, and airports.

---

## 14. Authentication

Implemented in `src/routeiq/session_auth.py`, `src/routeiq/auth_routes.py`, `src/routeiq/advanced_auth_routes.py`, and `src/routeiq/auth.py`:

- **Working Locally Today:**
  - **Email & Password** with **Argon2id** (`argon2-cffi`) password hashing—zero plaintext storage.
  - **Server-Managed HttpOnly Sessions** (`SameSite=Lax`, configurable `Secure` cookie in production, 14-day "Remember me" option, instant server-side revocation on logout).
  - **CSRF Double-Submit / Header Verification** on cookie-authenticated state-changing requests.
  - **5-Role RBAC & Approval Workflow:** Public guest registration is active immediately; Travel Agent & Hotel Owner registrations enter `pending_approval`; Admin & Executive accounts are never publicly registrable.
  - **WebAuthn Passkeys (`py_webauthn`):** Registration & login challenge/verification endpoints with RP ID and origin checks.
  - **Scoped API Keys (`X-API-Key`)** preserved for programmatic/CLI integration tests without exposing keys in frontend code.
- **Ready & Gated on External Credentials (Honest `configured: false` / HTTP 503 when unset):**
  - **Google OAuth/OIDC (`authlib`):** Requires `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`.
  - **Phone OTP (Twilio SMS):** Short 5-minute TTL, single-use HMAC-SHA256 hash storage, 30s cooldown, 5/hr rate limit, 5 max attempts, never logged or returned in API responses; requires `SMS_PROVIDER=twilio` + `TWILIO_*` env vars.
  - **Email Password Recovery:** Requires `SMTP_HOST` and `SMTP_FROM_EMAIL` (no fake success flow).

---

## 15. Database Architecture

SQLite with `PRAGMA foreign_keys = ON`, WAL journal mode, and additive idempotent migrations (`src/routeiq/migrations.py`):

- **28 Application Tables** (`29` entries in `sqlite_master` including `sqlite_sequence`):
  - **Catalog:** `hotels` (`1,651` records)
  - **Identity & Auth (8):** `users`, `roles`, `user_roles`, `sessions`, `hotel_owners`, `phone_otps`, `passkey_credentials`, `webauthn_challenges`
  - **Inventory & Pricing (6):** `room_types`, `rooms`, `room_amenities`, `rate_plans`, `room_pricing_rules`, `room_blocks`
  - **Dining (2):** `meal_plans`, `dietary_options`
  - **Bookings & Operations (5):** `bookings`, `booking_rooms`, `room_allocations`, `housekeeping_tasks`, `maintenance_requests`
  - **Guest Engagement & Governance (6):** `saved_hotels`, `guest_reviews`, `review_responses`, `notifications`, `notification_preferences`, `audit_logs`

Complete column, index, foreign-key, and isolation documentation: [docs/DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md).

---

## 16. Technology Stack

- **Backend:** Python 3.11+ (verified on Python 3.14.4), FastAPI, Uvicorn, Pydantic v2, SQLite3
- **ML & Simulation:** LightGBM, NumPy, Pandas, PyYAML, optional ONNX Runtime INT8 MiniLM (+ deterministic TF-IDF fallback)
- **Security & Auth:** `argon2-cffi`, `webauthn` (`py_webauthn`), `authlib`, `httpx`
- **Frontend:** Semantic HTML5, CSS3 (Obsidian & Crimson theme, `prefers-reduced-motion`), Vanilla JS ES Modules, Leaflet.js + CARTO/OSM tiles (with offline SVG/stop-list fallback), Chart.js
- **Verification & Visuals:** `pytest`, Playwright Chromium (isolated profile), Pillow (animated architecture GIFs)

---

## 17. Dataset Description and Provenance

| Source | Record Count | Purpose & Usage |
| :--- | :---: | :--- |
| **Synthetic Seeded Hotels (`src/routeiq/db.py`)** | `70` | Deterministic synthetic Indian & global hub hotels (1★–5★ across Bengaluru, Hyderabad, Goa, Anantapur, Tirupati, Mysuru, Warangal, Mumbai, Dubai, Singapore) powering repeatable tests and owner demo assignments |
| **Curated Kaggle TBO Hotels Subset (`data/kaggle_hotels_curated.json`)** | `1,581` | Streamed via `scripts/import_kaggle_hotels.py` from local Kaggle `hotels.csv` (never committed raw), HTML-stripped, validated GPS coordinates, 1★–5★ ratings across Indian transit corridors & global hubs |
| **Total SQLite Catalog (`hotels` table)** | **`1,651`** | Powers Explore Hotels, Map View, Transit Corridor Stopover Search (`POST /api/corridor-search`), and Travel Assistant nearby hotels |
| **Synthetic Supplier Benchmark Simulator (`src/routeiq/simulator.py`)** | `16` suppliers × `30` seeds × `200` searches | Strictly synthetic ground-truth offers, tail latencies, timeouts, supplier drift, room traps, and checkout chaos for `data/outputs/metrics.json` |

Synthetic demo hotel-owner accounts are explicitly assigned only to synthetic demo properties—never claiming real-world ownership of Kaggle properties.

---

## 18. Benchmark Methodology

- **Design:** `30` deterministic seeds (`42..71`), each running `25` warm-up searches (learning empirical supplier priors with zero ground-truth leakage into `static_top_k`) followed by `200` mixed-scenario searches across 5 stress regimes: `normal_replay`, `peak_5x_timeouts`, `supplier_drift`, `room_traps`, and `checkout_chaos_ambiguous`.
- **Confidence Intervals:** Two-sided Student-$t$ 95% CIs ($\text{df}=29,\; t_{0.025,29}=2.0452$) across the 30 seed means.
- **Honest Accounting Rules:**
  - `oracle_unthrottled_16` establishes the true 16-supplier unthrottled ceiling; `all_suppliers` evaluates throttled broadcast separately.
  - RPM-throttled requests are counted separately—never credited as "calls saved."
  - `realised_profit_per_1k` explicitly subtracts `failure_cost` on failed booking attempts.
  - `Supplier L2B` is defined explicitly as `supplier_calls / confirmed_bookings` (distinct from customer searches per booking, `~3.4:1`).

Full metric formulas and trade-off discussion: [docs/BENCHMARK_AUDIT.md](docs/BENCHMARK_AUDIT.md).

---

## 19. Actual Experimental Results

> **Label:** `SYNTHETIC_PROTOTYPE_BENCHMARK` — sourced verbatim from [data/outputs/metrics.json](data/outputs/metrics.json) and [data/outputs/summary.csv](data/outputs/summary.csv) (`30 seeds × 200 searches`, `25 warm-up/seed`, Student-$t$ 95% CIs).

### Strategy Comparison (7 Strategies)

| Strategy | Calls Saved % | Mean RPM Throttles | Search p95 (ms) [95% CI] | Exact Oracle % | Cheapest Recall % | Realised Profit / 1k (₹) [95% CI] | Kept Margin % | Supplier L2B | 1-Hop Failover % |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `oracle_unthrottled_16` | 0.00% | 0.0 | 1,538.9 | 100.00% | 100.00% | ₹12,288.0 | 28.53% | 53.73:1 | 94.30% |
| `all_suppliers` (throttled 16) | 0.00% | 23.5 | 1,523.5 | 99.95% | 99.42% | ₹12,285.2 | 28.54% | 53.35:1 | 94.30% |
| `static_top_k` (warm-up priors) | 68.75% | 0.0 | 778.9 | 85.23% | 31.70% | ₹12,137.7 | 28.66% | 17.04:1 | 95.10% |
| `random_k` (5) | 68.75% | 0.0 | 1,027.3 | 31.88% | 32.30% | ₹10,472.6 | 25.96% | 17.86:1 | 96.00% |
| `price_only_ranker` | 68.75% | 0.0 | 778.9 | 11.30% | 35.18% | ₹8,933.0 | 25.58% | 19.36:1 | 97.80% |
| **`routeiq_full` (fixed ε=0.12)** | **68.75%** | **0.0** | **751.7 [712.8, 790.6]** | **65.82%** | **32.33%** | **₹11,546.5 [10,983.0, 12,110.0]** | **27.89%** | **17.48:1** | **93.05%** |
| **`routeiq_decaying_eps` (0.20→0.03)** | **68.75%** | **0.0** | **748.1 [710.0, 786.3]** | **66.42%** | **33.28%** | **₹11,655.4 [11,073.6, 12,237.2]** | **28.00%** | **17.41:1** | **97.74%** |

### Component Ablations (`30 seeds × 200 searches`)

| Ablation Variant | Realised Profit / 1k (₹) | Kept Margin % | 1-Hop Failover % | Key Measured Effect |
| :--- | :---: | :---: | :---: | :--- |
| `routeiq_decaying_eps` (Full) | ₹11,655.4 | 28.00% | 97.74% | Balanced call reduction (`68.75%`), `748.1 ms` p95, `0` RPM throttles, `0` false merges |
| `no_failover` | ₹10,073.0 | 26.45% | 0.00% | Removing 1-hop failover loses **₹1,582.4 / 1k searches** in realised profit |
| `no_ev_ranker` | ₹8,158.7 | 23.60% | 97.80% | Removing EV ranking loses **₹3,496.7 / 1k searches** and **4.40 pp** kept margin |
| `no_embeddings` | ₹11,546.5 | 27.89% | 93.05% | Duplicate recall collapses to **51.9%** (vs. **100%** with similarity matching) |
| `no_bandit` | ₹12,137.7 | 28.66% | 95.10% | Higher steady-state profit in short horizon, worse post-drift drop (`-21.96%` vs. `-19.02%`) |

### Honest Trade-Offs & Technical Grounding

- **Coverage vs. Fan-Out:** Cutting fan-out by `68.75%` (`16 → 5`) reduces p95 search latency by `50.9%` (`1,523.5 ms → 748.1 ms`) and eliminates RPM throttling (`23.5 → 0.0`), while trading exact-oracle match (`66.42%`) and cheapest-offer recall (`33.28%`). In steady-state 200-search episodes, warm-up `static_top_k` achieves higher short-horizon profit (`₹12,137.7`) while `routeiq_decaying_eps` (`₹11,655.4`) outperforms fixed-$\varepsilon$ (`₹11,546.5`), lowers drift sensitivity (`-19.02%` vs. `-21.96%`), and fulfills contractual exposure floors (`SUP_06`, `SUP_11`).
- **Verified Literature & Industry Grounding** (design inspiration only; all numbers above come strictly from our own synthetic benchmark):
  - Chen, Wang, & Yuan (ICML 2013) — *Combinatorial Multi-Armed Bandits* (super-arm subset selection)
  - Li et al. (WWW 2010) — *Contextual-Bandit Approach to Personalized News Article Recommendation*
  - Dean & Barroso (CACM 2013) — *The Tail at Scale* (fan-out tail latency amplification)
  - Ke et al. (NeurIPS 2017) — *LightGBM*; Wang et al. (NeurIPS 2020) — *MiniLM*
  - Li et al. (PVLDB 2021, *Ditto*) & García-Ferrero et al. (EMNLP 2023) — entity matching & negation limitations motivating hard commercial-term guards
  - Dudík, Langford, & Li (ICML 2011) — *Doubly Robust Policy Evaluation* (Phase 2 off-policy evaluation roadmap)
  - Industry engineering patterns: Travelgate Traffic Optimizer, AWS Builders' Library (Timeouts, Retries, and Backoff with Jitter), Azure Architecture Center (Circuit Breaker), Stripe API (Idempotent Requests).

---

## 20. Automated Testing

All automated tests run against isolated databases with zero mutation of production or benchmark artifacts:

- **Pytest Unit & Integration Suite:** **`48/48 passed`** (`.\.venv\Scripts\python.exe -m pytest -q`) preserving all 40 prior tests plus 8 new Phase 3.6 tests (`tests/test_phase3_6_alignment.py`) covering hotel entity resolution, extended room compatibility, sightseeing two-stage matching & idempotency, content/image enrichment, two-stage listing ranking, price regret, and RBAC privacy.
- **Playwright Chromium E2E Verification:** **`19/19 passed`** (Phase 4 consolidated suite, `25/25` screenshots) + **`16/16 passed`** (Phase 3.6 multi-supplier alignment suite, `13/13` screenshots under `docs/screenshots/phase_3_6/`, **`0` page errors**, **`0` failed API requests**, **`0` overflows** across `1920x1080`, `1366x768`, `768x1024`, and `390x844`).

Full test report: [docs/FINAL_VERIFICATION.md](docs/FINAL_VERIFICATION.md).

---

## 21. Screenshots

All 25 genuine application screenshots captured via Playwright Chromium using synthetic test data (zero real credentials):

| Login & Provider Status | Explore Hotels & Filters | Dual-Month Date-Range Calendar |
| :---: | :---: | :---: |
| ![Login](docs/screenshots/01_login.png) | ![Hotel Search](docs/screenshots/03_hotel_search.png) | ![Calendar](docs/screenshots/04_calendar.png) |

| Unified Occupancy Selector | Live Minor-Unit Occupancy Pricing | 16 → 5 Supplier Routing Trace |
| :---: | :---: | :---: |
| ![Occupancy](docs/screenshots/05_guest_occupancy.png) | ![Dynamic Pricing](docs/screenshots/06_dynamic_pricing.png) | ![Supplier Routing](docs/screenshots/07_supplier_routing.png) |

| Checkout & 1-Hop Failover Recovery | Transit Corridor Route Planner | RouteIQ Travel Assistant |
| :---: | :---: | :---: |
| ![Failover Recovery](docs/screenshots/10_failover_recovery.png) | ![Route Planner](docs/screenshots/11_route_planner.png) | ![Travel Assistant](docs/screenshots/12_travel_assistant.png) |

| Hotel Owner Dashboard | Admin Operations & Supplier Health | Executive Business Analytics |
| :---: | :---: | :---: |
| ![Owner Dashboard](docs/screenshots/14_owner_dashboard.png) | ![Supplier Health](docs/screenshots/22_supplier_health.png) | ![Executive Dashboard](docs/screenshots/24_executive_dashboard.png) |

Complete 25-screenshot gallery index:
- `01_login.png` · `02_guest_registration.png` · `03_hotel_search.png` · `04_calendar.png` · `05_guest_occupancy.png`
- `06_dynamic_pricing.png` · `07_supplier_routing.png` · `08_room_matching.png` · `09_booking_checkout.png` · `10_failover_recovery.png`
- `11_route_planner.png` · `12_travel_assistant.png` · `13_notification_center.png` · `14_owner_dashboard.png` · `15_room_inventory.png`
- `16_room_allocation.png` · `17_food_dining.png` · `18_housekeeping.png` · `19_maintenance.png` · `20_guest_feedback.png`
- `21_admin_console.png` · `22_supplier_health.png` · `23_event_timeline.png` · `24_executive_dashboard.png` · `25_benchmark_comparison.png`

---

## 22. Installation Instructions

```powershell
# 1. Clone and enter workspace
git clone https://github.com/NANIPRABHAS1302/tbo-routeiq.git
cd tbo-routeiq

# 2. Create virtual environment and install dependencies
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -e .

# 3. Optional: copy environment template (placeholders only)
Copy-Item .env.example .env

# 4. Run full automated pytest suite
.\.venv\Scripts\python.exe -m pytest -q

# 5. Launch the consolidated 5-role FastAPI web platform
.\.venv\Scripts\uvicorn.exe routeiq.api:app --reload --port 8000
```

Open **`http://127.0.0.1:8000/`** in Chrome/Edge. OpenAPI docs remain available at `http://127.0.0.1:8000/docs`.

---

## 23. Demo Account Provisioning

No working privileged passwords or API keys are committed to Git. To provision local synthetic demo accounts (Guest, Travel Agent, Hotel Owner with assigned synthetic properties, Administrator, Executive) for a live demo:

```powershell
.\.venv\Scripts\python.exe scripts\seed_demo_accounts.py --generate-local
```

This writes freshly generated local credentials to `_local_logs/` (git-ignored) and seeds two synthetic demo properties with owner-managed rooms, meal plans, and dietary options. See [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md) for the complete 2-minute live walkthrough.

---

## 24. Limitations

- **Synthetic Supplier Simulation:** All 16-supplier search, latency, drift, profit, and failover benchmarks are generated from our seeded synthetic simulator—not live TBO.com wholesale APIs.
- **Pending External Auth Providers:** Google OAuth/OIDC, live Twilio SMS OTP, and SMTP password recovery are implemented and guarded behind environment variables, returning HTTP `503` / `configured: false` until production credentials are supplied in `.env`.
- **WebAuthn Passkey Hardware Testing:** Server-side `py_webauthn` challenge generation and signature verification are implemented and tested; full cross-device hardware authenticator testing requires an HTTPS production origin.
- **Browser Background Location:** The Travel Assistant uses on-device browser Geolocation while the tab is active and explicitly does **not** promise continuous GPS tracking when the browser is suspended or closed.
- **External Map / POI Services:** OSRM routing, CARTO map tiles, and OSM Overpass POIs depend on public endpoints; RouteIQ degrades cleanly to offline polyline/stop-list fallbacks and unavailable states without fabricating data.

---

## 25. Future Roadmap

1. **Phase 1 — Synthetic Prototype (Completed):** 16-supplier optimization engine, 0-false-merge dedup, 1-hop failover, 5-role web platform, 28 SQLite tables, 1,651 curated hotels, 40/40 pytest + 19/19 Playwright checks.
2. **Phase 2 — Shadow Mode & Live Connectors:** Replay live TBO / Hotelbeds / OTA search traffic passively, evaluate policies offline via Doubly Robust Off-Policy Evaluation (Dudík et al., ICML 2011), wire live Google OIDC / Twilio / SMTP credentials, and enable adaptive per-query Top-$K$.
3. **Phase 3 — Destination Canary & Sightseeing Extension:** Canary rollout on top Indian & GCC corridors (Bengaluru, Hyderabad, Goa, Dubai, Singapore) and extend the hard compatibility gate to **Sightseeing & Activities** (attraction ID, time-slot, transfer inclusion, ticket refundability).
4. **Phase 4 — Global Ramp:** Multi-region deployment with automated drift alerts, supplier SLA governance, and live commercial reconciliation.

---

## 26. Team Information

- **Event:** VoyageHack 4.0 · Round 2 (TBO.com)
- **Track:** Multi-Supplier Optimization
- **Team Name:** **Catch Me If You Can**
- **Members:**
  - **P. Lakshmi Narasimha Reddy**
  - **Chegireddy Pravallika Reddy**
- **Repository:** https://github.com/NANIPRABHAS1302/tbo-routeiq
- **Documentation Suite:** [Final Project Report](docs/FINAL_PROJECT_REPORT.md) · [System Architecture](docs/SYSTEM_ARCHITECTURE.md) · [Database Schema](docs/DATABASE_SCHEMA.md) · [API Reference](docs/API_REFERENCE.md) · [2-Minute Demo Guide](docs/DEMO_GUIDE.md) · [Final Verification](docs/FINAL_VERIFICATION.md) · [Submission Checklist](docs/SUBMISSION_CHECKLIST.md) · [Benchmark Audit](docs/BENCHMARK_AUDIT.md)
