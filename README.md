# TBO RouteIQ — AI-Powered Multi-Supplier Inventory Consolidation, Product Matching & Intelligent Ranking

> **One Inventory. Smarter Matching. Better Booking Decisions.**
>
> **Event:** TBO VoyageHack 4.0 — Round 2 &nbsp;|&nbsp; **Track:** Multi Supplier Optimization &nbsp;|&nbsp; **Team:** Catch Me If You Can (P. Lakshmi Narasimha Reddy & Chegireddy Pravallika Reddy)

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-100_OpenAPI_Paths-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![SQLite](https://img.shields.io/badge/SQLite-38_Tables-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Pytest](https://img.shields.io/badge/Pytest-61%2F61_Passing-22C55E)](tests/)
[![TBO Sandbox](https://img.shields.io/badge/TBO_Hotel_API_v2.1-Verified_Read--Only-E11D48)](submission/TBO_API_VALIDATION.md)

> **Evidence & Safety Disclosure:** TBO RouteIQ strictly separates **Official TBO Hotel API v2.1 Read-Only Sandbox observations** from **reproducible synthetic benchmarks** (`SYNTHETIC_PROTOTYPE_BENCHMARK`, `30 seeds × 200 searches`) and **Phase 3.6 independent evaluations**. The 16 multi-supplier routing benchmark sources are **simulated suppliers**, not 16 independently connected live providers. Transactional `Book`, `Cancel`, payment, and `PreBook` operations on external TBO APIs are **strictly disabled** (`READ-ONLY · BOOKING DISABLED`).

---

## Table of Contents
1. [Project Introduction](#1-project-introduction) · 2. [Official Problem Statement Alignment](#2-official-problem-statement-alignment) · 3. [Business Challenges](#3-business-challenges) · 4. [Proposed Solution](#4-proposed-solution) · 5. [System Architecture](#5-system-architecture) · 6. [Animated Workflows](#6-animated-workflows) · 7. [Official TBO Hotel Sandbox Integration](#7-official-tbo-hotel-sandbox-integration) · 8. [Synthetic Supplier Simulation](#8-synthetic-supplier-simulation) · 9. [Hotel Property Matching](#9-hotel-property-matching) · 10. [Commercial Room Compatibility](#10-commercial-room-compatibility) · 11. [Sightseeing Matching](#11-sightseeing-matching) · 12. [Content and Image Enrichment](#12-content-and-image-enrichment) · 13. [Supplier Routing](#13-supplier-routing) · 14. [Customer-Facing Recommendation Ranking](#14-customer-facing-recommendation-ranking) · 15. [Dynamic Pricing](#15-dynamic-pricing) · 16. [Booking Failover](#16-booking-failover) · 17. [Five User Roles](#17-five-user-roles) · 18. [Technology Stack](#18-technology-stack) · 19. [Database Architecture](#19-database-architecture) · 20. [Dataset Provenance](#20-dataset-provenance) · 21. [Mathematical Formulations](#21-mathematical-formulations) · 22. [Benchmark Results](#22-benchmark-results) · 23. [Ablation Analysis](#23-ablation-analysis) · 24. [Software Testing](#24-software-testing) · 25. [Application Screenshots](#25-application-screenshots) · 26. [Installation Instructions](#26-installation-instructions) · 27. [Demo Account Provisioning](#27-demo-account-provisioning) · 28. [Environment Configuration Using Placeholders](#28-environment-configuration-using-placeholders) · 29. [Limitations](#29-limitations) · 30. [Future Roadmap](#30-future-roadmap) · 31. [Team Members](#31-team-members)

---

## 1. Project Introduction

**TBO RouteIQ** is an end-to-end **Multi-Supplier Inventory Consolidation, Product Matching, and Intelligent Ranking** platform engineered for B2B and B2C travel distribution across **Hotels** and **Sightseeing & Experiences**.

At scale, travel distribution networks aggregate overlapping rooms and tours from dozens of upstream suppliers. RouteIQ unifies three tightly coupled engineering layers into one cohesive platform:

1. **Intelligent Supplier Routing & Resilience:** Selects only the highest-value eligible suppliers (`16 -> 5`) via LightGBM + decaying $\varepsilon$-greedy exploration while respecting per-supplier RPM token buckets, circuit breakers, API key failover, and contractual exposure floors.
2. **Commercially Safe Consolidation & Enrichment:** Unifies duplicate hotel properties, matches commercially equivalent rooms and sightseeing products with **hard commercial-term & negation gates**, and merges multi-supplier content and SHA-256/dHash deduplicated imagery.
3. **Dual-Objective Ranking & Revalidated Checkout Recovery:** Balances traveler-facing recommendation quality (`NDCG@10 = 0.9061`) with internal Conditional Expected Net Contribution ranking, integer minor-unit occupancy pricing, and strict 1-hop revalidated booking failover (`idempotency_key` + `AMBIGUOUS_CHECK` + `correlation_id`).

---

## 2. Official Problem Statement Alignment

Built directly against the **TBO VoyageHack 4.0 — Multi Supplier Optimization** problem statement across both **Hotels** and **Sightseeing**:

| Official VoyageHack 4.0 Objective | RouteIQ Implementation | Module(s) |
|---|---|---|
| **Duplicate hotel listing consolidation** | Hybrid Property Entity Resolution (normalized text + GIATA/external IDs + Haversine GPS + chain/country hard vetoes + `REVIEW_REQUIRED` queue) | `src/routeiq/property_matcher.py` |
| **Equivalent room-type matching** | **14+ hard commercial compatibility gates** (including `payment_terms` & unknown-status guards) + negation guards BEFORE TF-IDF/ONNX similarity | `src/routeiq/dedup.py` |
| **Property content & image enrichment** | Provenance-tracked multi-supplier attribute merging + resolution scoring + exact SHA-256 vs. perceptual dHash deduplication | `src/routeiq/content_enrichment.py`, `src/routeiq/image_enrichment.py` |
| **Price, availability, cancellation & payment comparison** | Occupancy-adjusted minor-unit payable comparison across equivalent offers + strict `Unknown` preservation for missing provider payment terms | `src/routeiq/pricing.py`, `static/js/compare.js` |
| **Sightseeing duplicate & inclusion matching** | Hard commercial gates separating transfer inclusion, meal inclusion, duration, access tier (Standard/Skip-the-Line/VIP), and cancellation | `src/routeiq/sightseeing_matcher.py`, `src/routeiq/sightseeing.py` |
| **Supplier reliability & utilization** | LightGBM + decaying $\varepsilon$-greedy Top-K routing, RPM token buckets, circuit breakers, primary/secondary key failover, and contractual exposure floors | `src/routeiq/router.py`, `src/routeiq/rate_limiter.py`, `src/routeiq/auth.py` |
| **Relevant listing-page ranking & checkout reliability** | Dual ranker (Customer Listing Ranker + Conditional EV Supplier Ranker) + TTL backup cache + 1-hop revalidated failover | `src/routeiq/listing_ranker.py`, `src/routeiq/ranker.py`, `src/routeiq/cache_failover.py` |

See [submission/OFFICIAL_REQUIREMENT_MAPPING.md](submission/OFFICIAL_REQUIREMENT_MAPPING.md) for the complete line-by-line traceability matrix.

---

## 3. Business Challenges

Multi-supplier travel aggregators face five compounding operational failures when scaling across hotels and sightseeing:

1. **Exhaustive Fan-Out & Look-to-Book (L2B) Pressure:** Querying all 16+ suppliers per search produces `53.35:1` Supplier L2B, `1,523.5 ms` p95 tail latency, and `23.5` RPM throttle rejections per simulated seed.
2. **Fragmented Duplicate Listings:** The same hotel or attraction appears multiple times across suppliers with spelling variations (`Bangalore` vs. `Bengaluru`), missing coordinates, and incomplete amenity/photo coverage.
3. **Commercially Unsafe Room & Tour Merges:** Naive NLP similarity merges *Room Only* with *Breakfast Included*, *Non-Refundable* with *Free Cancellation*, or *Ticket Only* tours with *Hotel Transfer Included* packages—creating immediate booking disputes and margin loss.
4. **Headline Price-Only Ranking Traps:** Sorting purely by lowest quoted price surfaces fragile, low-reliability suppliers whose checkout failures and churn penalties destroy realised profit (`₹8,933.0/1k` vs. `₹11,655.4/1k` under EV ranking).
5. **Unrevalidated Stale Cache & Ambiguous Timeout Double-Charges:** Confirming cached prices causes post-booking price disputes, while blind retries after supplier timeouts create duplicate guest charges.

---

## 4. Proposed Solution

RouteIQ implements an integrated, multi-role **FastAPI + SQLite + Vanilla ES-Module SPA** platform with explicit separation between **Official TBO Sandbox live read-only inventory** and **Synthetic Multi-Supplier Optimization**:

- **Hotels, Sightseeing & Transit Corridor Search:** `1,651` catalog hotels (`70` synthetic 1★–5★ India/UAE/SG + `1,581` curated real-world Kaggle TBO Hotels records), `30` synthetic sightseeing attractions (`90` commercial products / `150` offers), and an OSM **Route Planner** (`POST /api/corridor-search`) for highway stopovers.
- **Explicit Source Mode Switcher:** `SYNTHETIC` (16-supplier optimization engine), `TBO_API` (strictly live read-only TBO Hotel API v2.1 Sandbox with **zero silent synthetic fallback**), and `HYBRID_EVALUATION` (side-by-side labeled comparison).
- **Five Authenticated RBAC Roles:** Guest, Travel Agent, Hotel Owner (supporting direct inventory workspace), Administrator, and Executive.

---

## 5. System Architecture

```mermaid
flowchart LR
    UI["5-Role Web SPA<br/>(Guest · Agent · Owner · Admin · Executive)"] --> API["FastAPI Backend<br/>(100 OpenAPI Paths · RBAC · Argon2id)"]
    API --> ISM["Inventory Source Manager<br/>(SYNTHETIC | TBO_API | HYBRID)"]

    ISM -->|"SYNTHETIC / HYBRID"| SIM["16-Supplier Simulator<br/>(RPM Buckets · Circuit Breakers · Key Failover)"]
    ISM -->|"TBO_API / HYBRID (Read-Only)"| TBO["Official TBO Hotel API v2.1<br/>(CityList · CodeList · Details · Search)"]

    SIM --> RTR["LightGBM + Decaying ε-Greedy<br/>Top-K Router (16 -> 5)"]
    RTR --> MATCH["Consolidation & Matching<br/>(Property ER · 14-Field Room Gate · Sightseeing)"]
    TBO --> NORM["TBO Normalizer<br/>(USD Preserved · Payment Unknown · Read-Only)"]
    NORM --> MATCH

    MATCH --> ENR["Content & Image Enrichment<br/>(Provenance Merge · SHA-256 + dHash)"]
    ENR --> PRC["Dynamic Occupancy Pricing<br/>(Minor Units · Child Ages · Multi-Room)"]
    PRC --> RNK["Dual Ranking Layer<br/>(Internal Conditional EV + Customer Listing Ranker)"]
    RNK --> FAIL["TTL Backup Cache & 1-Hop Failover<br/>(Revalidation · Price Consent · Idempotency · AMBIGUOUS_CHECK)"]
    FAIL --> DB[("SQLite 38 Tables<br/>(Catalog · Match Groups · PMS · Audit Logs)")]
```

Full architectural breakdown: [submission/SYSTEM_ARCHITECTURE.md](submission/SYSTEM_ARCHITECTURE.md).

### Architecture & Workflow Diagrams

High-resolution `1600×900` widescreen vector diagrams (`.svg` + 2× high-DPI `.png` copies in `docs/diagrams/`):

| System Architecture | End-to-End Search, Matching & 1-Hop Failover |
|---|---|
| [![TBO RouteIQ System Architecture](docs/diagrams/01_system_architecture.svg)](docs/diagrams/01_system_architecture.svg) | [![End-to-End Search, Matching and 1-Hop Failover Workflow](docs/diagrams/02_search_failover_workflow.svg)](docs/diagrams/02_search_failover_workflow.svg) |
| [SVG](docs/diagrams/01_system_architecture.svg) · [High-DPI PNG](docs/diagrams/01_system_architecture.png) | [SVG](docs/diagrams/02_search_failover_workflow.svg) · [High-DPI PNG](docs/diagrams/02_search_failover_workflow.png) |

| Hybrid TBO Sandbox API v2.1 & Zero-Error Fallback | Hotel & Sightseeing Entity Resolution & Enrichment |
|---|---|
| [![Hybrid TBO Sandbox API v2.1 and Zero-Error Fallback Architecture](docs/diagrams/03_tbo_hybrid_api_flow.svg)](docs/diagrams/03_tbo_hybrid_api_flow.svg) | [![Hotel and Sightseeing Entity Resolution and Enrichment Pipeline](docs/diagrams/04_inventory_enrichment_pipeline.svg)](docs/diagrams/04_inventory_enrichment_pipeline.svg) |
| [SVG](docs/diagrams/03_tbo_hybrid_api_flow.svg) · [High-DPI PNG](docs/diagrams/03_tbo_hybrid_api_flow.png) | [SVG](docs/diagrams/04_inventory_enrichment_pipeline.svg) · [High-DPI PNG](docs/diagrams/04_inventory_enrichment_pipeline.png) |

---

## 6. Animated Workflows

All **15** core system workflows are documented as Mermaid source (`docs/architecture/*.mmd`), static vector (`docs/architecture/svg/`), static PNG (`docs/architecture/png/`), **animated data-flow GIFs** (`docs/architecture/gifs/`), and a standalone zero-dependency offline viewer at **[`docs/architecture/index.html`](docs/architecture/index.html)** (Play/Pause/Step/Speed/Zoom/Fullscreen).

> *Note: Animated diagrams are explanatory workflow simulations illustrating architecture data flow and decision branches—not live production telemetry.*

| Complete System Architecture | Official TBO Hotel API v2.1 Flow |
|---|---|
| ![Complete System Architecture](docs/architecture/gifs/01_complete_system_architecture.gif) | ![Official TBO API Integration](docs/architecture/gifs/03_official_tbo_api_integration.gif) |

| LightGBM + ε-Greedy Supplier Routing | 1-Hop Revalidated Booking Failover |
|---|---|
| ![Supplier Routing](docs/architecture/gifs/05_supplier_routing.gif) | ![Booking Failover](docs/architecture/gifs/12_booking_failover.gif) |

<details>
<summary><strong>View All 15 Architecture Diagrams & Animated GIF Links</strong></summary>

1. [01 Complete System Architecture](docs/architecture/01_complete_system_architecture.mmd) ([GIF](docs/architecture/gifs/01_complete_system_architecture.gif) · [SVG](docs/architecture/svg/01_complete_system_architecture.svg))
2. [02 Authentication & 5-Role RBAC](docs/architecture/02_authentication_and_roles.mmd) ([GIF](docs/architecture/gifs/02_authentication_and_roles.gif) · [SVG](docs/architecture/svg/02_authentication_and_roles.svg))
3. [03 Official TBO API Integration](docs/architecture/03_official_tbo_api_integration.mmd) ([GIF](docs/architecture/gifs/03_official_tbo_api_integration.gif) · [SVG](docs/architecture/svg/03_official_tbo_api_integration.svg))
4. [04 Inventory Source Manager](docs/architecture/04_inventory_source_manager.mmd) ([GIF](docs/architecture/gifs/04_inventory_source_manager.gif) · [SVG](docs/architecture/svg/04_inventory_source_manager.svg))
5. [05 Supplier Routing (`16 -> 5`)](docs/architecture/05_supplier_routing.mmd) ([GIF](docs/architecture/gifs/05_supplier_routing.gif) · [SVG](docs/architecture/svg/05_supplier_routing.svg))
6. [06 Hotel Entity Resolution](docs/architecture/06_hotel_entity_resolution.mmd) ([GIF](docs/architecture/gifs/06_hotel_entity_resolution.gif) · [SVG](docs/architecture/svg/06_hotel_entity_resolution.svg))
7. [07 Commercial Room Matching](docs/architecture/07_room_matching.mmd) ([GIF](docs/architecture/gifs/07_room_matching.gif) · [SVG](docs/architecture/svg/07_room_matching.svg))
8. [08 Sightseeing Matching](docs/architecture/08_sightseeing_matching.mmd) ([GIF](docs/architecture/gifs/08_sightseeing_matching.gif) · [SVG](docs/architecture/svg/08_sightseeing_matching.svg))
9. [09 Content & Image Enrichment](docs/architecture/09_content_image_enrichment.mmd) ([GIF](docs/architecture/gifs/09_content_image_enrichment.gif) · [SVG](docs/architecture/svg/09_content_image_enrichment.svg))
10. [10 Dynamic Occupancy Pricing](docs/architecture/10_dynamic_pricing.mmd) ([GIF](docs/architecture/gifs/10_dynamic_pricing.gif) · [SVG](docs/architecture/svg/10_dynamic_pricing.svg))
11. [11 Dual Listing & EV Ranking](docs/architecture/11_listing_ranking.mmd) ([GIF](docs/architecture/gifs/11_listing_ranking.gif) · [SVG](docs/architecture/svg/11_listing_ranking.svg))
12. [12 1-Hop Booking Failover](docs/architecture/12_booking_failover.mmd) ([GIF](docs/architecture/gifs/12_booking_failover.gif) · [SVG](docs/architecture/svg/12_booking_failover.svg))
13. [13 Supporting Property Management](docs/architecture/13_property_management.mmd) ([GIF](docs/architecture/gifs/13_property_management.gif) · [SVG](docs/architecture/svg/13_property_management.svg))
14. [14 SQLite Database Relationships](docs/architecture/14_database_relationships.mmd) ([GIF](docs/architecture/gifs/14_database_relationships.gif) · [SVG](docs/architecture/svg/14_database_relationships.svg))
15. [15 Complete Customer Journey](docs/architecture/15_complete_customer_journey.mmd) ([GIF](docs/architecture/gifs/15_complete_customer_journey.gif) · [SVG](docs/architecture/svg/15_complete_customer_journey.svg))

</details>

---

## 7. Official TBO Hotel Sandbox Integration

RouteIQ includes an isolated, strictly **read-only** provider package (`src/routeiq/integrations/`: `config.py`, `tbo_hotel.py`, `tbo_air.py`, `normalizer.py`, `inventory_manager.py`, `service.py`) verified against the authorized **Official TBO Holidays Hotel API v2.1 Sandbox** (`api.tbotechnology.in/TBOHolidays_HotelAPI`).

### Verified Live Read-Only Sandbox Observations

| Endpoint | Request Scope | Status | Observed Output | Measured Latency |
|---|---|---|---:|---:|
| `POST /CityList` | `CountryCode = IN` | `HTTP 200` / `Code 200` | **`1,137` Indian cities** (`Bengaluru = 111124`) | `1,567.3 ms` |
| `POST /TBOHotelCodeList` | `CityCode = 111124` | `HTTP 200` / `Code 200` | **`4,674` Bengaluru hotel codes** | `2,452.6 ms` |
| `POST /Hoteldetails` | `3` Bengaluru codes | `HTTP 200` / `Code 200` | **`3` full property profiles** | `685.1 ms` |
| `POST /Search` | `40` Bengaluru codes (2A, 2N) | `HTTP 200` / `Code 200` | **`17` hotels / `76` room offers (`USD`)** | `2,988.9 ms` |
| **`IntegrationService` End-to-End** | `35` codes + `/Hoteldetails` | `CONNECTED` | **`15` normalized hotels / `69` offers (`USD`)** | `2,762.2 ms` |

- **Field Coverage Observed:** **`100.0%`** availability, **`100.0%`** cancellation policy, **`100.0%`** native `USD` currency preserved verbatim, **`0.0%`** payment terms preserved honestly as `None` (`Payment: Unknown`), **`33.3%`** image/amenity enrichment.
- **Strict Non-Substitution & Safety:** `TBO_API` mode never silently substitutes simulated hotels on failure/timeout; transactional `Book`, `Cancel`, payment, and `PreBook` are hard-disabled (`booking_enabled = False`, UI badge `READ-ONLY · BOOKING DISABLED`); TBO Air auth (`xmloutapi.tboair.com/API/V1/Authenticate/ValidateAgency`) is isolated in `tbo_air.py` so Air status never affects Hotel search.
- **Zero-Credential Out-of-the-Box Mode:** Verified in an isolated temporary clone with no `.env`—RouteIQ boots cleanly into `SYNTHETIC` mode without requiring private credentials.

Full report: [submission/TBO_API_VALIDATION.md](submission/TBO_API_VALIDATION.md).

---

## 8. Synthetic Supplier Simulation

To evaluate multi-supplier optimization reproducibly with known counterfactual ground truth (including skipped suppliers), `src/routeiq/simulator.py` models **16 heterogeneous simulated hotel suppliers** with:

- **Log-normal tail latency** and realistic timeout distributions,
- **Per-supplier RPM token buckets** (`src/routeiq/rate_limiter.py`) with separate tracking of throttled calls vs. calls saved,
- **Resilient API key failover** (`src/routeiq/auth.py`, primary -> secondary rotation on simulated `401`/`429`),
- **Five operational scenarios:** Normal Replay, 5× Peak + Timeouts, Mid-Run Supplier Drift, Adversarial Room Traps, and Checkout Chaos + Ambiguous Timeouts.

> *Clarification:* These 16 suppliers are simulated inside `simulator.py` for controlled multi-supplier benchmarking; they are **not** 16 independently connected live providers.

---

## 9. Hotel Property Matching

`src/routeiq/property_matcher.py` consolidates duplicate property records from multiple suppliers into canonical properties:

- **Normalization:** Standardizes city aliases (`Bangalore` ↔ `Bengaluru`, `SG` ↔ `Singapore`, `UAE` ↔ `United Arab Emirates`), address tokens (`Rd` ↔ `Road`), and hotel brand suffixes.
- **Hard Veto Gates:** Cross-country mismatches, Haversine distance violations (missing GPS is **never** treated as `0 km`), and distinct named locality/chain branches (e.g., *Airport* vs. *Whitefield*) are rejected as `DISTINCT`. Conflicting trusted external IDs (e.g., conflicting GIATA IDs) are routed to `REVIEW_REQUIRED` for operator adjudication.
- **Measured Result (`data/outputs/phase_3_6/evaluation.json`, `n=13` synthetic benchmark pairs):** **`Precision = 1.00`**, **`Recall = 1.00`**, **`F1 = 1.00`**, **`92.31%`** 3-class exact accuracy (`MATCHED` / `DISTINCT` / `REVIEW_REQUIRED`).

---

## 10. Commercial Room Compatibility

`src/routeiq/dedup.py` enforces strict **commercial safety first** before semantic similarity:

- **14+ Hard Commercial Compatibility Attributes:** `hotel_id`, `check_in`, `check_out`, `adults`, `children_ages`, `meal_plan`, `refundable`, `cancel_deadline_hrs`, `bed_type`, `view`, `smoking`, `accessible`, `currency`, `tax_inclusive`, and `payment_terms`.
- **Unknown-Status & Negation Safety Guards:** Missing/unknown commercial terms (`None`/`unknown`) **never** merge with known terms; explicit polarity guards block `"non-refundable"` vs. `"refundable"`, `"no breakfast"` vs. `"breakfast"`, `"non-smoking"` vs. `"smoking"`, and room/view tier conflicts (`Club`/`Suite`/`Sea View` vs. `City View`).
- **Semantic Similarity Stage:** ONNX INT8 MiniLM embeddings with deterministic token/TF-IDF cosine fallback.
- **Measured Result:** **`0` false merges** across **`580`** Phase 1 synthetic pairs + **`0` false merges** across **`58`** independent Step 2 holdout pairs (**`100%` precision, `100%` recall**). Ablating embeddings (`no_embeddings`) drops duplicate recall from **`100.0% -> 51.9%`**.

---

## 11. Sightseeing Matching

`src/routeiq/sightseeing_matcher.py` and `src/routeiq/sightseeing.py` extend commercial multi-supplier consolidation to **Sightseeing & Experiences** (`30` synthetic attractions, `90` commercial products, `150` synthetic supplier offers):

- **Hard Compatibility Gates:** Attraction entity, tour date, **transfer inclusion**, **meal inclusion**, **access type** (Standard / Skip-the-Line / VIP), cancellation policy, currency, language, and duration tolerance.
- **Measured Result (`n=13` adversarial synthetic pairs):** **`Precision = 1.00`**, **`Recall = 1.00`**, **`F1 = 1.00`** with zero unsafe merges across transfer/meal/access mismatches.

---

## 12. Content and Image Enrichment

- **Content Enrichment (`src/routeiq/content_enrichment.py`):** Merges supplier descriptions, coordinates, check-in/out policies, and amenity sets with per-field source provenance. Fixture completeness improved from **`70.84% -> 95.84%` (+25.00 pp)**.
- **Image Enrichment (`src/routeiq/image_enrichment.py`):** Scores resolution/aspect quality, detects **exact duplicates via SHA-256** separately from **perceptual near-duplicates via dHash**, flags low-resolution imagery, and builds an ordered primary gallery (**`100%`** accuracy across `n=5` Pillow fixtures).

---

## 13. Supplier Routing

`src/routeiq/router.py` implements **Contextual Top-K Supplier Routing (`16 -> 5`)**:

- **LightGBM Utility Estimator:** Predicts expected supplier contribution from query context (destination, lead time, nights, demand tier) and rolling supplier health metrics.
- **Bounded Decaying $\varepsilon$-Greedy Exploration:** Decays exploration smoothly from $\varepsilon_0 = 0.20 \to \varepsilon_{\min} = 0.03$ to adapt to mid-run supplier drift without paying excessive stationary exploration tax.
- **Operational Guardrails:** Respects per-supplier RPM limits, failure cooldown circuit breakers, contractual minimum exposure floors (`SUP_06`, `SUP_11`), and emits structured decision reason codes.
- **Experimental Adaptive Top-K (Phase 3.6):** Dynamically expands $K = 5 \to 8$ on high-value/high-dispersion queries, improving cheapest-offer recall from **`30.33% -> 44.67%`** and cutting mean price regret by **30.6%** (`3.347% -> 2.324%`) while still saving **`55.14%`** of calls.

---

## 14. Customer-Facing Recommendation Ranking

RouteIQ intentionally separates **internal supplier selection** (`ranker.py`) from **customer-facing listing ranking** (`listing_ranker.py`):

- **Internal Supplier Ranker:** Maximizes Conditional Expected Net Contribution subject to configurable margin-floor and price-cap guardrails.
- **Customer-Facing Listing Ranker:** Transparently ranks consolidated hotels and sightseeing experiences across price competitiveness, cancellation flexibility, supplier reliability, content/image richness, star/review rating, and proximity—emitting human-readable *"Why this offer?"* explanations without exposing internal supplier net margins.
- **Independent Ground-Truth Evaluation (`40 queries × 15 items`, latent traveler utility grades `0..3`):** RouteIQ Listing Ranker achieves **`NDCG@10 = 0.9061`** and **`P@5 = 0.9450`**, outperforming Price-Only (`0.8245` / `0.9050`) and Random (`0.6935` / `0.7550`).

---

## 15. Dynamic Pricing

`src/routeiq/pricing.py` calculates authoritative backend prices strictly in **integer minor units** (paise/cents) to eliminate floating-point drift:

- Computes room base nightly rates × nights × room count, extra-adult charges beyond included occupancy, **age-band child pricing** (complimentary / child slab / extra bed), meal-plan supplements, optional extras, mandatory fees, and taxes.
- Enforces configurable occupancy bounds (`Adults 1–30`, `Children 0–15`, `Rooms 1–10`) with dynamic child-age selectors and debounced live recalculation.
- **Zero External Double-Charging:** For live TBO Sandbox quotes where occupancy and meals are already bundled into `TotalFare`, RouteIQ preserves the authoritative provider total verbatim.

---

## 16. Booking Failover

`src/routeiq/cache_failover.py` implements commercially safe synthetic checkout recovery:

1. **TTL-Bounded Backup Store:** Stores ranked backup offer fingerprints and policy snapshots with strict expiry—**never auto-confirms from cache**.
2. **Strict 1-Hop Revalidated Failover:** If the primary supplier fails or goes unavailable, RouteIQ revalidates live price and availability on at most **1** backup supplier (`97.74%` `[95.50%, 99.99%]` recovery rate under `routeiq_decaying_eps`).
3. **Explicit `price_delta` Consent Gate:** If backup price increases beyond tolerance, checkout pauses and requires explicit agent/customer confirmation.
4. **Strict Idempotency & `AMBIGUOUS_CHECK`:** Every attempt carries a stable `idempotency_key` preventing double bookings; ambiguous supplier timeouts return `AMBIGUOUS_CHECK` so callers reconcile status before retrying.
5. **End-to-End `correlation_id` Traceability:** Every state transition is logged and searchable in the Admin Operations Console.

---

## 17. Five User Roles

| Role | Access Scope & Key Capabilities |
|---|---|
| **Guest / Traveler** | Public registration, Discover Hotels & Experiences, Date-Range Calendar, Multi-Room/Child-Age Selector, Compare Offers, Route Planner (OSM Map), Saved Items, My Bookings, Printable Receipts, Verified Reviews, Notifications, Travel Assistant. |
| **Travel Agent** | Approval-gated; full booking & comparison workspace + expandable `16 -> K` Supplier Routing Trace + Inventory Source Switcher (`SYNTHETIC` / `TBO_API` / `HYBRID_EVALUATION`) + simulated 1-hop failover drawer. |
| **Hotel Owner** | Approval-gated, strictly property-isolated supporting PMS workspace (14 operational sections: rooms, AC/Non-AC, rate plans, meal/dietary options, allocations, check-in/out, housekeeping, maintenance, dining, review responses). |
| **Administrator** | Routing Settings (`POST /api/admin/config` with HTTP 422 bounds validation), 16-Supplier Health & RPM Matrix, External Provider Integration Panel (live TBO Sandbox status & read-only test), Property/Room/Sightseeing/Enrichment/Ranking Inspectors, `correlation_id` Audit Timeline, User Approvals, Developer Tools. |
| **Executive** | Business Analytics Hub strictly separating **A. Synthetic Prototype Benchmarks** (30-seed 95% CI charts, 7-strategy comparison, 4 ablations, Phase 3.6 price competitiveness & ranking, OTA Gap Matrix) from **B. Official TBO API Validation**. |

---

## 18. Technology Stack

- **Backend:** Python 3.11+, FastAPI (`100` OpenAPI paths), Uvicorn, Pydantic v2, httpx (async/sync HTTP client with strict timeouts).
- **ML & Matching:** LightGBM, NumPy, Pandas, SciPy (Student-$t$ CIs), RapidFuzz, Pillow (image quality + dHash/SHA-256), PyYAML.
- **Security & Auth:** `argon2-cffi` (Argon2id password hashing), HttpOnly/SameSite session cookies, RBAC middleware, optional WebAuthn (`webauthn`) & OAuth (`authlib`) scaffolding.
- **Frontend:** Semantic HTML5, modern CSS3 (Obsidian `#080B12` & Crimson `#E11D48` dark theme + light toggle, `prefers-reduced-motion`), framework-free Vanilla JavaScript ES Modules, Chart.js (with offline DOM fallback), Leaflet.js + OpenStreetMap (with offline route fallback).
- **Database & Testing:** SQLite (`38` application tables), Pytest (`61` automated tests), Playwright Chromium (automated live E2E verification).

---

## 19. Database Architecture

SQLite (`routeiq.db`) manages **38 application tables** across six logical domains (`src/routeiq/db.py`, `src/routeiq/auth_service.py`, `src/routeiq/pms.py`, `src/routeiq/sightseeing.py`):

- **Hotel & Geographic Catalog:** `hotels` (`1,651` records), `canonical_property_mappings`, `saved_hotels`, `guest_reviews`, `review_responses`.
- **Sightseeing & Experiences:** `attractions` (`30`), `sightseeing_products` (`90`), `sightseeing_inclusions`, `sightseeing_time_slots`, `sightseeing_supplier_offers` (`150`), `sightseeing_inventory`, `sightseeing_match_groups`, `sightseeing_bookings`, `sightseeing_reviews`.
- **Supporting Hotel Owner PMS & Pricing:** `hotel_owners`, `room_types`, `rooms`, `room_amenities`, `room_pricing_rules`, `rate_plans`, `meal_plans`, `dietary_options`, `room_blocks`, `room_allocations`, `housekeeping_tasks`, `maintenance_requests`.
- **Bookings & Transactions:** `bookings`, `booking_rooms`.
- **Authentication & RBAC:** `users`, `roles`, `user_roles`, `sessions`, `passkey_credentials`, `webauthn_challenges`, `phone_otps`.
- **Notifications & Audit:** `notifications`, `notification_preferences`, `audit_logs`.

---

## 20. Dataset Provenance

| Dataset / Source | Records | Provenance & Licensing / Usage Policy |
|---|---:|---|
| **Synthetic Curated Seed** (`src/routeiq/db.py`) | `70` hotels (`1★–5★`) | Reproducible synthetic properties across Indian states/mandals (Bengaluru, Hyderabad, Anantapur, Tirupati, Warangal, Mysuru, Goa, Maharashtra) + Dubai & Singapore. |
| **Curated Real-World Kaggle TBO Hotels Subset** (`data/kaggle_hotels_curated.json`) | `1,581` hotels (`1,651` total) | Compact (<3 MB) cleaned subset streamed via `scripts/import_kaggle_hotels.py` from local Kaggle TBO Hotels CSV (valid GPS, 1★–5★, stripped HTML across 40+ Indian cities & global hubs). Raw multi-hundred-MB `hotels.csv` / `archive.zip` is **never** committed to Git. |
| **Synthetic Sightseeing Catalog** (`src/routeiq/sightseeing.py`) | `30` attractions / `90` products / `150` offers | Reproducible synthetic sightseeing fixtures testing transfer, meal, duration, and access differentiation. |
| **Official TBO Hotel API v2.1 Sandbox** | Live read-only (`15` normalized hotels / `69` offers in Bengaluru test) | Accessed at runtime via local git-ignored `.env` credentials; no raw confidential payloads are committed to the repository. |

---

## 21. Mathematical Formulations

1. **Conditional Expected Net Contribution (`src/routeiq/ranker.py`):** Failure cost applies **only** when a booking is attempted, never on unbooked searches:
   $$\text{EV}(o) = P_{\text{book}}(o)\cdot\Big[(1 - p_{\text{fail}}(o))\cdot(P_{\text{sell}} - C_{\text{net}} - F_{\text{fees}} - L_{\text{cancel}}) - p_{\text{fail}}(o)\cdot C_{\text{fail}}\Big]$$
   Soft price-cap penalty applies strictly to `rank_score`, never distorting reported $\text{EV}$.
2. **Commercially Safe Room Deduplication (`src/routeiq/dedup.py`):**
   $$D(a, b) = 1 \iff H(a, b) = 1 \;\land\; N(a, b) = 0 \;\land\; \text{sim}(a, b) \ge \tau$$
   where $H(a,b)=1$ enforces 14+ hard commercial gates (including `payment_terms` & unknown-status guards) and $N(a,b)=0$ enforces negation & room/view tier guards.
3. **Decaying $\varepsilon$-Greedy Contextual Exploration (`src/routeiq/router.py`):** $\varepsilon_t = \max(\varepsilon_{\min}, \varepsilon_0 \gamma^t)$ ($\varepsilon_0 = 0.20, \varepsilon_{\min} = 0.03$).
4. **Integer Minor-Unit Occupancy Pricing (`src/routeiq/pricing.py`):** $T_{\text{payable}} = R \cdot N \cdot (B_{\text{room}} + A_{\text{extra}} r_{\text{adult}} + \sum f_{\text{child}}(\text{age}_c) + M_{\text{meal}}) + E_{\text{extras}} + F_{\text{mandatory}} + \text{Tax}$.
5. **Independent Listing Ranking Evaluation:** $\text{NDCG}@10 = \text{DCG}@10 / \text{IDCG}@10$ against independent latent traveler utility grades (`0..3`).

Complete derivations and KPI formulas: [submission/MATHEMATICAL_FORMULATIONS.md](submission/MATHEMATICAL_FORMULATIONS.md) & [docs/BENCHMARK_AUDIT.md](docs/BENCHMARK_AUDIT.md).

---

## 22. Benchmark Results

### A. Frozen 30-Seed Multi-Supplier Benchmark (`data/outputs/metrics.json` — `SYNTHETIC_PROTOTYPE_BENCHMARK`)

*Protocol: `30` random seeds × `200` searches/seed (`25` warm-up searches/seed), `16` simulated suppliers, Student-$t$ `95%` confidence intervals ($df=29$).*

| Strategy | Calls Saved % | RPM Throttles | Search p95 (ms) | Realised Profit / 1k (₹) | EV / 1k (₹) | Kept Margin % | Supplier L2B | 1-Hop Failover % | Exact Oracle % | Cheapest Recall % | Drift Score % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `oracle_unthrottled_16` | 0.00% | 0.0 | 1,538.9 | 12,288.0 | 11,284.3 | 28.53% | 53.73:1 | 94.30% | 100.00% | 100.00% | -16.21% |
| `all_suppliers` (throttled 16) | 0.00% | **23.5** | 1,523.5 | 12,285.2 | 11,283.9 | 28.54% | 53.35:1 | 94.30% | 99.95% | 99.42% | -16.23% |
| `static_top_k` (warm-up K=5) | 68.75% | 0.0 | 778.9 | 12,137.7 | 11,083.5 | 28.66% | 17.04:1 | 95.07% | 85.23% | 31.70% | -21.96% |
| `random_k` (K=5) | 68.75% | 0.0 | 1,027.3 | 10,472.6 | 9,268.0 | 25.96% | 17.86:1 | 95.97% | 31.88% | 32.30% | -17.58% |
| `price_only_ranker` (K=5) | 68.75% | 0.0 | 778.9 | 8,933.0 | 7,522.8 | 25.58% | 19.36:1 | 97.83% | 11.30% | 35.18% | -28.34% |
| `routeiq_full` (fixed $\varepsilon=0.12$) | 68.75% | 0.0 | 751.7 | 11,546.5 | 10,602.7 | 27.89% | 17.48:1 | 93.05% | 65.82% | 32.33% | -19.60% |
| **`routeiq_decaying_eps` (0.20→0.03)** | **68.75%** | **0.0** | **748.1** `[710.0, 786.3]` | **11,655.4** `[11,073.6, 12,237.2]` | **10,650.6** `[10,397.8, 10,903.3]` | **28.00%** | **17.41:1** | **97.74%** `[95.50%, 99.99%]` | **66.42%** | **33.28%** | **-19.02%** |

### B. Independent Phase 3.6 Evaluations (`data/outputs/phase_3_6/evaluation.json` — `SYNTHETIC_PHASE_3_6_EVALUATION`)

- **Price Competitiveness (`10 seeds × 150 identical searches`):** Fixed $K=5$ (`routeiq_decaying_eps`) achieves `30.33%` cheapest-equivalent recall and `3.347%` mean price regret; **Experimental Adaptive Top-K (`K=5->8`)** lifts cheapest-equivalent recall to **`44.67%` (+14.34 pp)**, lowers mean price regret to **`2.324%` (-30.6%)**, and lifts EV coverage to **`85.20%`**, at `7.18` calls/search (**`55.14%`** calls saved, `882.1 ms` p95).
- **Entity Resolution, Matching, Enrichment & Listing Ranking:** Property ER **`F1 = 1.00`** (`92.31%` 3-class exact); Room Dedup **`0/638`** false merges (`100%` P/R); Sightseeing Matching **`F1 = 1.00`**; Content Enrichment **`70.84% -> 95.84%`**; Image Dedup **`100%`**; Independent Listing Ranking **`NDCG@10 = 0.9061`**, **`P@5 = 0.9450`** (vs. Price-Only `0.8245` / `0.9050`).

Full benchmark tables: [submission/FINAL_BENCHMARK_RESULTS.md](submission/FINAL_BENCHMARK_RESULTS.md).

---

## 23. Ablation Analysis

Evaluating component removals against `routeiq_full` across the same 30 synthetic seeds (`data/outputs/metrics.json`):

| Ablation | Realised Profit / 1k (₹) | Delta vs. `routeiq_full` | Kept Margin % | 1-Hop Failover % | Dup Recall % | Search p95 (ms) | Drift Score % | Impact Summary |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `routeiq_full` (reference) | 11,546.5 | — | 27.89% | 93.05% | 100.0% | 751.7 | -19.60% | Full pipeline baseline |
| `no_ev_ranker` | **8,158.7** | **-₹3,387.8** | **23.60%** | 96.65% | 100.0% | 751.7 | -23.48% | Largest profit destruction (-29.3%) |
| `no_failover` | **10,073.0** | **-₹1,473.5** | **26.45%** | **0.00%** | 100.0% | 751.7 | -19.60% | Unrecovered checkout failures erode margin |
| `no_embeddings` | 11,546.5 | ₹0.0 | 27.89% | 93.05% | **51.9%** | 741.7 | -19.60% | Nearly half of true room duplicates missed |
| `no_bandit` | 12,137.7 | +₹591.2 | 28.66% | 95.07% | 100.0% | 778.9 | **-21.96%** | No exploration tax in short stationary runs, but slower p95, no exposure floors & worse drift |

---

## 24. Software Testing

- **Pytest Suite:** **`61 / 61` passed** (`.\.venv\Scripts\python.exe -m pytest -q`) covering formulas, 14-field room compatibility & Step 2 holdout, failover & idempotency, Phase 0 infra (DB/RPM/key failover), Phase 1 engine, Phase 2 metrics & 422 validation, Phase 3 Web UI, Phase 3.3 auth/RBAC/PMS isolation, Phase 3.5 calendar/occupancy/pricing/assistant, Phase 3.6 property/sightseeing/enrichment/ranking, and Phase 3.7 official TBO client/normalizer/source-mode contracts.
- **Browser E2E & Live Sandbox Verification:** Automated isolated Playwright Chromium verification (`verify_phase4_1_final.py`) testing all 5 RBAC roles, live read-only `TBO_API` Bengaluru search (`TBO SANDBOX INVENTORY`, `USD`, `Payment: Unknown`, `READ-ONLY`, `0` synthetic cards), 1-hop failover checkout + matching `correlation_id` Admin trace, zero browser page errors, zero failed API calls, and capturing all **20** verified screenshots.
- **Fresh Checkout & Dependency Hygiene:** `pip check` clean (`No broken requirements found`), fresh isolated clone verified running cleanly in `SYNTHETIC` mode with zero `.env` credentials.

Full test report: [submission/FINAL_TEST_REPORT.md](submission/FINAL_TEST_REPORT.md).

---

## 25. Application Screenshots

All 20 sanitized final screenshots were captured directly from the live running FastAPI + Playwright Chromium application (`docs/screenshots/final/`):

| Homepage (`Discover Hotels & Experiences`) | Live Official TBO Sandbox Inventory (`USD`, Read-Only) |
|---|---|
| ![Homepage](docs/screenshots/final/02_homepage.png) | ![Live TBO Sandbox Inventory](docs/screenshots/final/04_tbo_sandbox_inventory.png) |

| `16 -> 5` Supplier Routing Trace | 1-Hop Revalidated Booking Failover |
|---|---|
| ![Supplier Routing](docs/screenshots/final/06_supplier_routing.png) | ![Booking Failover](docs/screenshots/final/13_booking_failover.png) |

| Admin External Provider Integration (`CONNECTED`) | Executive Hub (Synthetic Benchmarks + Official TBO Validation) |
|---|---|
| ![Provider Integration](docs/screenshots/final/16_provider_integration.png) | ![Executive Dashboard](docs/screenshots/final/18_executive_dashboard.png) |

<details>
<summary><strong>View All 20 Final Screenshots Gallery</strong></summary>

| # | Screen | File |
|---:|---|---|
| 01 | Login & RBAC Authentication | [01_login.png](docs/screenshots/final/01_login.png) |
| 02 | Homepage (`Discover Hotels & Experiences`) | [02_homepage.png](docs/screenshots/final/02_homepage.png) |
| 03 | Hotel Search & Multi-Filter Workspace | [03_hotel_search.png](docs/screenshots/final/03_hotel_search.png) |
| 04 | Live Official TBO Sandbox Inventory (`TBO_API`, `USD`) | [04_tbo_sandbox_inventory.png](docs/screenshots/final/04_tbo_sandbox_inventory.png) |
| 05 | Live TBO Sandbox Hotel Card Details | [05_sandbox_hotel_details.png](docs/screenshots/final/05_sandbox_hotel_details.png) |
| 06 | `16 -> 5` Supplier Routing Trace | [06_supplier_routing.png](docs/screenshots/final/06_supplier_routing.png) |
| 07 | Admin Hotel Property Matching Inspector | [07_hotel_matching.png](docs/screenshots/final/07_hotel_matching.png) |
| 08 | Admin Commercial Room Matching Inspector | [08_room_matching.png](docs/screenshots/final/08_room_matching.png) |
| 09 | Sightseeing & Experiences Search | [09_sightseeing_search.png](docs/screenshots/final/09_sightseeing_search.png) |
| 10 | Sightseeing Side-by-Side Comparison | [10_sightseeing_comparison.png](docs/screenshots/final/10_sightseeing_comparison.png) |
| 11 | Admin Content & Image Enrichment Inspector | [11_content_enrichment.png](docs/screenshots/final/11_content_enrichment.png) |
| 12 | Dynamic Minor-Unit Occupancy Pricing | [12_dynamic_pricing.png](docs/screenshots/final/12_dynamic_pricing.png) |
| 13 | 1-Hop Revalidated Booking Failover Drawer | [13_booking_failover.png](docs/screenshots/final/13_booking_failover.png) |
| 14 | Supporting Hotel Owner Inventory Dashboard | [14_owner_dashboard.png](docs/screenshots/final/14_owner_dashboard.png) |
| 15 | Admin Operations Console & Routing Settings | [15_admin_console.png](docs/screenshots/final/15_admin_console.png) |
| 16 | Admin External Provider Integration (`CONNECTED`) | [16_provider_integration.png](docs/screenshots/final/16_provider_integration.png) |
| 17 | `correlation_id` Audit Event Timeline | [17_event_timeline.png](docs/screenshots/final/17_event_timeline.png) |
| 18 | Executive Hub (Benchmarks + Official TBO Validation) | [18_executive_dashboard.png](docs/screenshots/final/18_executive_dashboard.png) |
| 19 | Executive 7-Strategy & 4-Ablation Charts | [19_benchmark_results.png](docs/screenshots/final/19_benchmark_results.png) |
| 20 | Executive Price Competitiveness & Ranking Charts | [20_price_competitiveness.png](docs/screenshots/final/20_price_competitiveness.png) |

</details>

---

## 26. Installation Instructions

### Windows PowerShell
```powershell
git clone https://github.com/NANIPRABHAS1302/tbo-routeiq.git
cd tbo-routeiq
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### Run Automated Tests
```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

### Launch TBO RouteIQ Web Platform (Synthetic Mode Works Without `.env`)
```powershell
.\.venv\Scripts\python.exe -m uvicorn routeiq.api:app --reload --port 8000
```
Open **`http://127.0.0.1:8000/`** (Interactive API docs: `http://127.0.0.1:8000/docs`; offline architecture viewer: open `docs/architecture/index.html`).

---

## 27. Demo Account Provisioning

No privileged credentials are ever committed to Git. To provision local demonstration accounts for all five roles (`guest`, `agent`, `owner`, `admin`, `executive`), set local environment variables (or `.env`) and run the idempotent seeding utility:

```powershell
$env:ROUTEIQ_DEMO_ADMIN_PW="<choose-strong-local-password>"
$env:ROUTEIQ_DEMO_EXEC_PW="<choose-strong-local-password>"
$env:ROUTEIQ_DEMO_OWNER_PW="<choose-strong-local-password>"
$env:ROUTEIQ_DEMO_AGENT_PW="<choose-strong-local-password>"
$env:ROUTEIQ_DEMO_GUEST_PW="<choose-strong-local-password>"
.\.venv\Scripts\python.exe scripts\seed_demo_accounts.py
```

Public guests can also self-register directly on the Sign In / Register modal; Travel Agent and Hotel Owner registrations enter `PENDING_APPROVAL` until approved by an Administrator.

---

## 28. Environment Configuration Using Placeholders

Copy `.env.example` to a local `.env` file (strictly git-ignored). Never commit real credentials:

```dotenv
ROUTEIQ_ENV=development
ROUTEIQ_DATA_SOURCE_MODE=SYNTHETIC

# Optional Official TBO Hotel API v2.1 Sandbox (Read-Only Search/Test only)
TBO_HOTEL_BASE_URL=https://api.tbotechnology.in/TBOHolidays_HotelAPI
TBO_HOTEL_USERNAME=<your-tbo-hotel-username>
TBO_HOTEL_PASSWORD=<your-tbo-hotel-password>
TBO_HOTEL_ENABLED=false
TBO_PROVIDER_ENV=sandbox
TBO_API_TIMEOUT_SECONDS=10.0

# Optional TBO Air Authentication (isolated from Hotel API)
TBO_AIR_AUTH_URL=https://xmloutapi.tboair.com/API/V1/Authenticate/ValidateAgency
TBO_AIR_USERNAME=<your-tbo-air-username>
TBO_AIR_PASSWORD=<your-tbo-air-password>
TBO_AIR_CLIENT_ID=<your-tbo-air-client-id>
TBO_AIR_ENABLED=false
```

---

## 29. Limitations

1. **Synthetic Multi-Supplier Scale vs. Single-Feed Sandbox:** Multi-supplier routing (`16 -> 5`), RPM throttling, circuit breakers, and 1-hop failover benchmarks are measured in our reproducible 16-supplier simulator, while live external validation uses a single authorized read-only TBO Hotel API v2.1 Sandbox feed.
2. **Read-Only External Integration:** Live `Book`, `Cancel`, payment processing, and transactional `PreBook` are deliberately disabled on external APIs.
3. **Fixed-$K$ Cheapest-Offer Recall Trade-Off:** Fixed $K=5$ of 16 yields `30.3–33.3%` cheapest-equivalent recall under idiosyncratic supplier price shocks (addressed via Experimental Adaptive Top-K in Phase 3.6).
4. **Sandbox Metadata Gaps:** Official TBO Sandbox responses returned `0.0%` payment terms and `33.3%` image/amenity coverage in the tested Bengaluru batch; RouteIQ preserves missing values honestly rather than fabricating them.
5. **Single-Node Prototype Storage:** SQLite and in-memory RPM buckets are suitable for prototype validation and require PostgreSQL + Redis for distributed production traffic.

---

## 30. Future Roadmap

1. **Phase 1 — Prototype & Read-Only Sandbox *(Completed)*:** Full 5-role platform, 16-supplier optimization engine, Hotels + Sightseeing matching, 30-seed benchmarks, `61/61` pytest tests, and verified read-only TBO Hotel API v2.1 Sandbox integration.
2. **Phase 2 — Shadow Mode & Doubly Robust Off-Policy Evaluation:** Deploy passively alongside live multi-supplier traffic using Doubly Robust OPE (Dudík et al., ICML 2011) and add live Hotelbeds/Expedia/Sightseeing supplier connectors.
3. **Phase 3 — Destination Canary (`Adaptive Top-K`):** Roll out `Adaptive Top-K (5 -> 8)` on 2–3 high-volume cities with automated circuit-breaker rollback and live FX normalization.
4. **Phase 4 — Global Multi-Supplier Ramp:** Migrate state to PostgreSQL + pgvector and Redis distributed RPM token buckets with authorized production `PreBook`/`Book` reconciliation workflows.

### Technical Grounding & References
- Chen, Wang, & Yuan (ICML 2013) — Combinatorial Multi-Armed Bandits (super-arm subset selection)
- Li, Chu, Langford, & Schapire (WWW 2010) — Contextual Bandits
- Dean & Barroso (CACM 2013) — *The Tail at Scale* (fan-out tail latency)
- Ke et al. (NeurIPS 2017) — LightGBM; Wang et al. (NeurIPS 2020) — MiniLM
- Li et al. (PVLDB 2021, Ditto) & García-Ferrero et al. (EMNLP 2023) — Entity matching & negation limitations motivating hard commercial-term gates
- Dudík, Langford, & Li (ICML 2011) — Doubly Robust Off-Policy Evaluation (Phase 2 roadmap)
- Industry Engineering Patterns: Travelgate Traffic Optimizer, AWS Builders' Library (Timeouts & Retries), Azure Architecture Center (Circuit Breaker), Stripe Idempotent Requests.

*All reported call savings, latency, recall, NDCG, and profit figures come strictly from our own reproducible synthetic benchmarks and evaluations—not from external literature.*

---

## 31. Team Members

**Team Name:** Catch Me If You Can  
**Event:** TBO VoyageHack 4.0 — Round 2 (Track: Multi Supplier Optimization)

- **P. Lakshmi Narasimha Reddy**
- **Chegireddy Pravallika Reddy**

**GitHub Repository:** https://github.com/NANIPRABHAS1302/tbo-routeiq
