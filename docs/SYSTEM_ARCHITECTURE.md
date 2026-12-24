# TBO RouteIQ — System Architecture

This document describes the complete implemented architecture of **TBO RouteIQ** based directly on the codebase under `src/routeiq/` and `static/`.

Interactive offline visual walkthrough (with step controls, speed, and zoom): [docs/architecture/index.html](architecture/index.html).  
> **Note:** Architecture animations are explanatory visual simulations of implemented logic and do not display live production telemetry.

---

## Capability Status Matrix

| Capability | Status | Code Location |
| :--- | :--- | :--- |
| LightGBM + Bounded/Decaying $\varepsilon$-Greedy Supplier Router (`16 → K`) | **Implemented (Synthetic Benchmark)** | `src/routeiq/router.py` |
| RPM Token Buckets, Circuit Breakers, 401/429 Key Failover | **Implemented (Synthetic Benchmark)** | `src/routeiq/rate_limiter.py`, `src/routeiq/auth.py` |
| 15-Field Hard Compatibility Gate + Negation/View/Unknown Guards + TF-IDF/ONNX | **Implemented & Verified (0/580 & 0/58)** | `src/routeiq/dedup.py` |
| Conditional EV Ranker + Margin Floor & Price-Cap Guardrails | **Implemented & Verified** | `src/routeiq/ranker.py` |
| TTL Backup Cache, 1-Hop Revalidated Failover, `idempotency_key`, `AMBIGUOUS_CHECK` | **Implemented & Verified** | `src/routeiq/cache_failover.py` |
| Authoritative Minor-Unit Dynamic Occupancy Pricing Engine | **Implemented & Verified** | `src/routeiq/pricing.py` |
| Transactional SQLite PMS (28 App Tables, `BEGIN IMMEDIATE`, 1,651 Hotels) | **Implemented & Verified** | `src/routeiq/db.py`, `src/routeiq/migrations.py`, `src/routeiq/pms_service.py` |
| Email/Argon2id Auth, HttpOnly Sessions, CSRF, 5-Role RBAC, WebAuthn Passkeys | **Implemented & Verified** | `src/routeiq/session_auth.py`, `src/routeiq/auth_routes.py`, `src/routeiq/advanced_auth_routes.py` |
| Transit Corridor Stopover Search (OSRM + Offline Polyline Fallback) | **Implemented (Live OSRM + Fallback)** | `src/routeiq/corridor.py` |
| Travel Assistant & Nearby POIs (Haversine + SQLite + OSM Overpass) | **Implemented (On-Device GPS + Demo Mode)** | `src/routeiq/travel_assistant_routes.py`, `static/js/travel-assistant.js` |
| Google OAuth/OIDC, Live Twilio SMS OTP, SMTP Password Recovery | **Pending External Provider Credentials** | `src/routeiq/advanced_auth_routes.py` (gated via `.env`) |
| Live TBO / Hotelbeds Wholesale Connectors & Doubly Robust OPE | **Future (Phase 2 Roadmap)** | Planned |

---

## 01 · System Architecture Overview

![System Architecture GIF](architecture/gifs/01_system_architecture.gif)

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
    CORE -->|Direct PMS / Owner / Auth| PMS["Transactional SQLite PMS (28 Tables)<br/>BEGIN IMMEDIATE · Minor-Unit Pricing · Notifications"]
    CACHE --> OBS["Correlation-ID Audit Log & 30-Seed Telemetry<br/>(metrics.py -> data/outputs/metrics.json)"]
    PMS --> OBS
    OBS --> DONE([Verified Response & UI State])
```

---

## 02 · Authentication & 5-Role RBAC

![Authentication & RBAC GIF](architecture/gifs/02_authentication_rbac.gif)

```mermaid
flowchart LR
    START([User / API Client]) --> MODE{"Auth Method?"}
    MODE -->|Email + Password| ARGON["Argon2id Verify (session_auth.py)"]
    MODE -->|Passkey| WEBAUTHN["WebAuthn Challenge & Signature Verify<br/>(py_webauthn · RP/Origin Check)"]
    MODE -->|Phone OTP / Google OIDC| EXT{"External Provider Configured?"}
    EXT -->|No| ERR503([HTTP 503 Provider Unconfigured])
    EXT -->|Yes| VERIFY["HMAC-SHA256 Single-Use OTP / OIDC Verify<br/>(Guest Role Only — No Privilege Escalation)"]
    ARGON --> STAT{"Account Status == active?"}
    WEBAUTHN --> STAT
    VERIFY --> STAT
    STAT -->|No: pending/suspended| DENY([HTTP 403 Account Restricted])
    STAT -->|Yes| SESS["Create SQLite Session + CSRF Token<br/>HttpOnly SameSite=Lax Cookie"]
    SESS --> RBAC["Enforce Role Scope & Property Ownership<br/>(guest · travel_agent · hotel_owner · admin · executive)"]
    RBAC --> ALLOW([Authorized Endpoint Access])
```

---

## 03 · Multi-Supplier Routing (16 → K)

![Supplier Routing GIF](architecture/gifs/03_supplier_routing.gif)

```mermaid
flowchart LR
    START([SearchRequest: 16 Candidate Suppliers]) --> CB{"Circuit Breaker Open?"}
    CB -->|Yes| EXCL_CB["Exclude (excluded_circuit_open)"]
    CB -->|No| RPM{"RPM Token Available?"}
    RPM -->|No| EXCL_RPM["Throttle Separately (excluded_rpm_throttled)"]
    RPM -->|Yes| FLOOR{"Contract Exposure Floor Deficit?"}
    FLOOR -->|Yes: SUP_06 / SUP_11| KEEP_FL["Reserve Slot (selected_contract_floor)"]
    FLOOR -->|No| SCORE["LightGBM / Empirical Utility Score"]
    SCORE --> EPS{"Bounded/Decaying ε Explore?"}
    EPS -->|Yes| EXPL["Sample Exploratory Supplier<br/>(selected_epsilon_explore)"]
    EPS -->|No| EXPLOIT["Pick Highest Utility<br/>(selected_lgbm_exploit)"]
    KEEP_FL --> FAN["Query Selected Top 4–5 Suppliers<br/>(401/429 Primary->Secondary Key Failover)"]
    EXPL --> FAN
    EXPLOIT --> FAN
    FAN --> DONE([Offers + Structured Decision Trace])
```

---

## 04 · Commercial Room Matching & Deduplication

![Room Deduplication GIF](architecture/gifs/04_room_deduplication.gif)

```mermaid
flowchart LR
    START([Candidate Offer Pair a, b]) --> HARD{"H(a,b) == 1?<br/>14 Core Fields + payment_terms<br/>+ No Unknown Status Merge"}
    HARD -->|No| REJ_H["Reject: Incompatible Commercial Terms<br/>(incompatible_merge_attempts++)"]
    HARD -->|Yes| NEG{"N(a,b) == 0?<br/>No Negation / View / Room-Tier Conflict"}
    NEG -->|No| REJ_N["Reject: Near-Miss Trap Blocked<br/>(0 False Merges: 580 + 58 Holdout)"]
    NEG -->|Yes| SIM{"sim(a,b) >= τ?<br/>ONNX MiniLM or Deterministic TF-IDF"}
    SIM -->|No| KEEP_SEP["Keep Distinct Room Offers"]
    SIM -->|Yes| MERGE["Safe Cluster Merge<br/>(true_duplicates++)"]
    REJ_H --> DONE([Verified Deduplicated Offer Set])
    REJ_N --> DONE
    KEEP_SEP --> DONE
    MERGE --> DONE
```

---

## 05 · Dynamic Occupancy Pricing Engine

![Dynamic Pricing GIF](architecture/gifs/05_dynamic_pricing.gif)

```mermaid
flowchart LR
    START([Dates · Adults · Children Ages · Rooms · Meal · Extras]) --> VAL["Validate ISO Dates, Occupancy Bounds (1–30A, 0–15C, 1–10R)<br/>& Per-Room Capacity (HTTP 422 on violation)"]
    VAL --> RULE["Load Owner Pricing Rule (room_pricing_rules)<br/>Minor Units (INR Paise)"]
    RULE --> INC{"Supplier Quote Already<br/>Includes Occupancy/Meal?"}
    INC -->|Yes| NODBL["Skip Surcharge (No Double-Charge)"]
    INC -->|No| CALC["Compute Extra Adults + Child Age Bands<br/>(Complimentary 0–5y) + Meal Tariff + Extra Beds"]
    NODBL --> TAX["Add Applicable Tax (bps) & Mandatory Fees"]
    CALC --> TAX
    TAX --> RANK["Conditional EV Ranker<br/>Score = P_book*((1-p_fail)*Net - p_fail*FailureCost)"]
    RANK --> OUT([Authoritative Minor-Unit Breakdown & Final Payable])
```

---

## 06 · Booking Revalidation, 1-Hop Failover & Idempotency

![Booking Failover GIF](architecture/gifs/06_booking_failover.gif)

```mermaid
flowchart LR
    START([Booking Request + idempotency_key + correlation_id]) --> IDEM{"Seen idempotency_key?"}
    IDEM -->|Yes| REPLAY([Return Prior Result — Zero Double Booking])
    IDEM -->|No| REVAL["Live Revalidate Primary Offer<br/>(Never Auto-Confirm From Cache)"]
    REVAL --> PSTAT{"Primary Outcome?"}
    PSTAT -->|Confirmed| OK([CONFIRMED + Receipt + Audit Event])
    PSTAT -->|Ambiguous Timeout| AMB([AMBIGUOUS_CHECK — Reconcile Before Retry])
    PSTAT -->|Unavailable / Error| HOP["1-Hop Compatible Backup Revalidation<br/>(TTL Cache Fingerprint)"]
    HOP --> BSTAT{"Backup Outcome?"}
    BSTAT -->|Price Increased & No Consent| CONS([PRICE_CONSENT_REQUIRED + price_delta])
    BSTAT -->|Confirmed / Consented| REC([RECOVERED_VIA_BACKUP + Audit Event])
    BSTAT -->|Backup Ambiguous Timeout| AMB
    BSTAT -->|Backup Unavailable| STOP([FAILED_SAFE — Strict 1-Hop Limit])
```

---

## 07 · Hotel-Owner Property & Operations Management

![Hotel Owner Management GIF](architecture/gifs/07_hotel_owner_management.gif)

```mermaid
flowchart LR
    START([Authenticated Hotel Owner]) --> ISO{"Verify hotel_owners Assignment<br/>& approval_status == approved"}
    ISO -->|Denied| F403([HTTP 403 Cross-Owner Blocked])
    ISO -->|Authorized| OPS{"Owner Module"}
    OPS -->|Inventory & Pricing| INV["Manage Rooms, AC/Amenities,<br/>Meal Plans, Dietary & Occupancy Rules"]
    OPS -->|Bookings & Allocation| ALLOC["BEGIN IMMEDIATE Transactional Allocation<br/>Check [check_in, check_out) Overlap & Blocks"]
    OPS -->|Stay Lifecycle| STAY["Confirmed -> Checked-In -> Checked-Out<br/>Auto-Create Housekeeping Task"]
    OPS -->|Maintenance| MAINT["Create Maintenance Block<br/>(Blocks Allocation; Protects Confirmed Stays)"]
    STAY --> HK["Complete & Inspect Housekeeping<br/>Restore Room to clean_ready"]
    INV --> KPI([Live SQLite Dashboard KPIs & Notifications])
    ALLOC --> KPI
    MAINT --> KPI
    HK --> KPI
```

---

## 08 · Relational Database Architecture (28 Application Tables)

![Database Relationships GIF](architecture/gifs/08_database_relationships.gif)

```mermaid
erDiagram
    USERS ||--o{ USER_ROLES : holds
    ROLES ||--o{ USER_ROLES : defines
    USERS ||--o{ SESSIONS : authenticates
    USERS ||--o{ HOTEL_OWNERS : owns
    HOTELS ||--o{ HOTEL_OWNERS : assigned_to
    HOTELS ||--o{ ROOM_TYPES : categorizes
    HOTELS ||--o{ ROOMS : contains
    ROOMS ||--o{ ROOM_AMENITIES : features
    HOTELS ||--o{ ROOM_PRICING_RULES : configures
    HOTELS ||--o{ MEAL_PLANS : serves
    HOTELS ||--o{ DIETARY_OPTIONS : supports
    USERS ||--o{ BOOKINGS : places
    HOTELS ||--o{ BOOKINGS : hosts
    BOOKINGS ||--o{ BOOKING_ROOMS : reserves
    BOOKINGS ||--o{ ROOM_ALLOCATIONS : assigns
    ROOMS ||--o{ ROOM_ALLOCATIONS : occupied_by
    ROOMS ||--o{ MAINTENANCE_REQUESTS : requires
    ROOMS ||--o{ ROOM_BLOCKS : blocked_by
    ROOMS ||--o{ HOUSEKEEPING_TASKS : cleaned_via
    BOOKINGS ||--o| GUEST_REVIEWS : verified_by
    GUEST_REVIEWS ||--o| REVIEW_RESPONSES : answered_by
    USERS ||--o{ NOTIFICATIONS : receives
    USERS ||--o| NOTIFICATION_PREFERENCES : customizes
```

---

## 09 · Notification Centre & Quiet-Hours Workflow

![Notification Workflow GIF](architecture/gifs/09_notification_workflow.gif)

```mermaid
flowchart LR
    START([Trigger Event: Booking / Price / Travel / Owner / Review]) --> PREF["Load User notification_preferences<br/>(Category Toggle & Quiet Hours)"]
    PREF --> DEDUP{"UNIQUE(user_id, dedup_key)<br/>Already Delivered?"}
    DEDUP -->|Yes| SKIP([Duplicate Prevented])
    DEDUP -->|No| INSERT["Persist User-Scoped Notification in SQLite"]
    INSERT --> UI["Update Header Bell Unread Badge & Drawer"]
    UI --> PUSH{"Browser Permission Granted<br/>& Outside Quiet Hours?"}
    PUSH -->|Yes| BNOTIF["Show In-App + Browser Notification"]
    PUSH -->|No| INAPP["In-App Notification Only"]
    BNOTIF --> READ([User Marks Read / Mark All Read · Owner-Isolated])
    INAPP --> READ
```

---

## 10 · RouteIQ Travel Assistant & Nearby POIs

![Travel Assistant GIF](architecture/gifs/10_travel_assistant.gif)

```mermaid
flowchart LR
    START([Guest / Agent Opens Travel Assistant]) --> DEST["Select Confirmed Booking Destination,<br/>Route Hub, or Manual Coordinates"]
    DEST --> MODE{"Tracking Mode?"}
    MODE -->|Live GPS| PERM{"Explicit Click & Browser<br/>Geolocation Granted?"}
    PERM -->|Denied| STOP_D([Clear Status Message · Zero Tracking])
    PERM -->|Granted| GPS["On-Device watchPosition<br/>(Accuracy Check + Hysteresis · No Server Track Log)"]
    MODE -->|Simulated Demo| SIM["Explicitly Labeled SIMULATED JOURNEY (DEMO)"]
    GPS --> HAV["Compute Haversine Straight-Line Distance (km)<br/>(Not Road Distance or Driving Time)"]
    SIM --> HAV
    HAV --> TH{"Crossed 50 / 25 / 10 / 5 / 1 km<br/>Threshold (Once Per Journey)?"}
    TH -->|Yes| ALERT["POST /api/travel-assistant/alert<br/>Deduplicated Notification"]
    TH -->|No| NEAR["Load Nearby SQLite Hotels &<br/>OSM Overpass POIs (Attribution)"]
    ALERT --> ARR{"<= 0.8 km or User Stops / Logs Out?"}
    ARR -->|Yes| STOP([Clear watchPosition · Monitoring Stopped])
    ARR -->|No| NEAR
```

---

## 11 · 30-Seed Synthetic Benchmark & Telemetry Pipeline

![Benchmark Pipeline GIF](architecture/gifs/11_benchmark_pipeline.gif)

```mermaid
flowchart LR
    START([30 Seeds: 42..71]) --> WARM["25 Warm-Up Searches / Seed<br/>Learn Empirical Supplier Priors (No Leak)"]
    WARM --> SIM["200 Mixed-Scenario Searches / Seed<br/>Normal · 5x Peak · Drift · Traps · Chaos"]
    SIM --> STRAT["Compare 7 Strategies & 4 Ablations<br/>oracle_16 · all_16 · static · random · price_only · routeiq · decaying_eps"]
    STRAT --> PILLAR["Compute 4 Webinar Pillars + Realised Profit<br/>Subtracting failure_cost · Throttles Separate"]
    PILLAR --> CI["Two-Sided Student-t 95% CIs (df=29, t=2.0452)"]
    CI --> EXPORT["Export data/outputs/metrics.json & summary.csv"]
    EXPORT --> EXEC([Executive Hub GET /api/metrics + Chart.js])
```

---

## 12 · End-to-End Synchronized Multi-Role User Journey

![Complete User Journey GIF](architecture/gifs/12_complete_user_journey.gif)

```mermaid
flowchart LR
    G1([Guest Registers & Logs In]) --> G2["Search with Dual-Month Calendar<br/>& Unified Occupancy Selector"]
    G2 --> G3["Dynamic Occupancy Pricing &<br/>Direct or 1-Hop Failover Booking"]
    G3 --> O1["Owner Dashboard & Room Allocation<br/>Receive Synced Booking + Alert"]
    O1 --> O2["Owner Check-In -> Check-Out -> Auto Housekeeping"]
    O2 --> G4["Guest Submits Verified 6-Category Review"]
    G4 --> A1["Admin Audits correlation_id, Users & Reviews"]
    A1 --> E1([Executive Views Read-Only 4-Pillar Analytics])
```
