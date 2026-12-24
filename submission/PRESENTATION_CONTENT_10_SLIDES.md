# TBO RouteIQ — 10-Slide Executive Pitch Deck Content

**Event:** TBO VoyageHack 4.0 — Round 2 | **Track:** Multi Supplier Optimization  
**Team:** Catch Me If You Can — P. Lakshmi Narasimha Reddy & Chegireddy Pravallika Reddy  
**Title:** TBO RouteIQ — AI-Powered Multi-Supplier Inventory Consolidation, Product Matching & Intelligent Ranking  
**Tagline:** *One Inventory. Smarter Matching. Better Booking Decisions.*

---

## Slide 1 — Title & Headline Metrics
- **Title:** TBO RouteIQ: One Inventory. Smarter Matching. Better Booking Decisions.
- **Subtitle:** AI-Powered Multi-Supplier Inventory Consolidation, Product Matching & Intelligent Ranking across Hotels & Sightseeing.
- **Headline Strip (Synthetic 30-Seed Benchmark):** `68.75%` Supplier Calls Saved | `748.1 ms` Search p95 (`-50.9%` vs. All-16) | `0/638` False Room Merges | `97.74%` 1-Hop Failover Recovery
- **Live Sandbox Badge:** Verified Read-Only against Official TBO Hotel API v2.1 (`1,137` IN Cities · `4,674` Bengaluru Codes · `15` Normalized Hotels / `69` USD Offers).

## Slide 2 — The Multi-Supplier Problem
- B2B travel aggregators integrate overlapping inventory from 16+ hotel & sightseeing suppliers, creating five compounding pain points:
  1. **Supplier Fan-Out & L2B Pressure:** Broadcasting every search to all suppliers causes `53.35:1` Supplier L2B, `1,523.5 ms` p95 tail latency, and `23.5` RPM throttles/seed.
  2. **Duplicate Listings & Fragmented Content:** Same hotel or tour listed repeatedly with inconsistent names, addresses, and missing amenities/images.
  3. **Unsafe Room & Tour Merges:** Naive string matching merges Room-Only with Breakfast, Non-Refundable with Refundable, or No-Transfer tours with Guided Transfer packages.
  4. **Price-Only Ranking Traps:** Sorting solely by headline price selects fragile, low-margin, high-failure offers (`₹8,933/1k` profit vs. `₹11,655/1k` with EV ranking).
  5. **Checkout Failures & Double Bookings:** Unrevalidated cache confirms stale prices; ambiguous timeouts trigger duplicate charges.

## Slide 3 — Solution Overview: One Inventory, Smarter Matching, Better Decisions
- **End-to-End Platform Built on FastAPI + SQLite (`38` tables, `100` OpenAPI paths) + Vanilla ES-Module SPA (`5` RBAC Roles):**
  - **Explore Hotels (`1,651` catalog properties) & Sightseeing (`30` attractions / `90` products / `150` offers) + Route Planner (OSM Corridor Stopovers).**
  - **Live Source Switcher:** Explicit separation between `SIMULATED SUPPLIER INVENTORY`, `TBO SANDBOX INVENTORY` (read-only live API), and `HYBRID EVALUATION` — zero silent synthetic fallbacks.
  - **Supporting Hotel Owner PMS Workspace** for direct property inventory, room/AC/meal/dietary pricing, allocations, and housekeeping.

## Slide 4 — System Architecture
- **Pipeline Flow (Visualized in 15 Animated Diagrams + `docs/architecture/index.html`):**
  `5-Role Web SPA -> FastAPI RBAC & Source Manager -> (16-Supplier LightGBM + Decaying ε-Greedy Router | Official TBO Hotel API v2.1 Read-Only) -> Property ER + 14-Field Room Gate + Sightseeing Matcher -> Content & SHA-256/dHash Image Enrichment -> Minor-Unit Occupancy Pricing -> Dual Ranker (Internal EV + Customer Listing Ranker) -> TTL Backup + 1-Hop Revalidated Failover + Correlation-ID Audit Log -> SQLite (38 Tables)`.

## Slide 5 — Inventory Consolidation & Safe Matching (Hotels + Sightseeing)
- **Hotel Property Entity Resolution:** Normalized name/address/postal + trusted IDs + Haversine GPS with hard cross-country & branch-conflict vetoes -> **`F1 = 1.00`** (`92.31%` 3-class exact accuracy; conflicting GIATA IDs flagged `REVIEW_REQUIRED`).
- **Commercial Room Deduplication Rule:** $D(a,b) = 1 \iff H(a,b)=1 \land N(a,b)=0 \land \text{sim}(a,b)\ge\tau$.
  - **14+ hard commercial gates** (`payment_terms`, refundability, cancel deadline, meal plan, bed, view, smoking, child ages, currency, tax) + **negation & unknown-status guards** BEFORE semantic similarity.
  - **Result:** **`0 / 638` false merges** (`580` Phase 1 + `58` Step 2 independent holdout; `100%` precision & recall).
- **Sightseeing Matching:** Hard gates on transfer, meal, access type, duration, and cancellation -> **`F1 = 1.00`** (`n=13`).
- **Content & Image Enrichment:** Completeness **`70.84% -> 95.84%` (+25 pp)**; **`100%`** exact SHA-256 vs. perceptual dHash duplicate detection.

## Slide 6 — Intelligent Routing, Dual Ranking & Checkout Reliability
- **Contextual Top-K Router:** LightGBM + decaying $\varepsilon$-greedy (`0.20 -> 0.03`) enforces RPM token buckets, circuit breakers, API key failover (`401/429`), and contractual exposure floors (`SUP_06`, `SUP_11`).
- **Dual Ranking:**
  - *Internal Supplier Ranker:* Conditional Expected Net Contribution $\text{EV} = P_{\text{book}}[(1-p_{\text{fail}})(P_{\text{sell}} - C_{\text{net}} - F - L) - p_{\text{fail}} C_{\text{fail}}]$ with margin floor & price-cap guardrails.
  - *Customer Listing Ranker:* Multi-factor traveler utility achieving **`NDCG@10 = 0.9061`**, **`P@5 = 0.9450`** on independent ground truth (vs. `0.8245` price-only).
- **Checkout Failover:** TTL backup cache -> strict 1-hop live revalidation -> explicit `price_delta` consent -> `idempotency_key` deduplication -> `AMBIGUOUS_CHECK` on ambiguous timeout -> `correlation_id` Ops trace.

## Slide 7 — Official TBO Hotel API v2.1 Read-Only Sandbox Verification
- **Verified Live Against `api.tbotechnology.in/TBOHolidays_HotelAPI`:**
  - `CityList` (`IN`): `1,137` cities (`Bengaluru = 111124`, `1,567 ms`).
  - `TBOHotelCodeList`: `4,674` Bengaluru hotel codes (`2,453 ms`).
  - `Search` + `Hoteldetails`: `17` raw hotels / `76` offers -> **`15` normalized hotels / `69` room offers** in **`USD`** (`2,762 ms`).
  - **Honest Field Telemetry:** `100%` availability & cancellation coverage, `0%` payment terms preserved cleanly as `Payment: Unknown`, `33.3%` image/amenity coverage.
  - **Strict Safety:** Transactional `Book`/`Cancel`/`PreBook` disabled (`READ-ONLY · BOOKING DISABLED`), credentials strictly in git-ignored `.env`.
- *(Embed `04_tbo_sandbox_inventory.png` & `16_provider_integration.png`)*

## Slide 8 — Verified Synthetic Benchmarks & Ablations (30 Seeds, 95% CIs)
- **`routeiq_decaying_eps` vs. Throttled All-16 (`SYNTHETIC_PROTOTYPE_BENCHMARK`):**
  - Calls Saved: **`68.75%`** | RPM Throttles: **`0.0`** (vs. `23.5`) | Supplier L2B: **`17.41:1`** (vs. `53.35:1`)
  - Search p95: **`748.1 ms [710.0, 786.3]`** (vs. `1,523.5 ms`, **-50.9%**)
  - Realised Profit / 1k: **`₹11,655.4 [11,073.6, 12,237.2]`** (+₹2,722/1k vs. Price-Only) | Kept Margin: **`28.00%`** | 1-Hop Failover: **`97.74%`**
- **Ablation Proof:** Removing EV ranker costs **`-₹3,388/1k`**; removing failover costs **`-₹1,474/1k`**; removing embeddings drops duplicate recall **`100% -> 51.9%`**.
- *(Embed `18_executive_dashboard.png` & `19_benchmark_results.png`)*

## Slide 9 — Honest Trade-Offs & Price Competitiveness
- **Transparent Audit:**
  - Fixed $K=5$ of 16 yields `30.3–33.3%` cheapest-offer recall (near the `31.25%` 5/16 baseline when price shocks are idiosyncratic).
  - **Experimental Adaptive Top-K (`K=5->8`, Phase 3.6):** Lifts cheapest-offer recall **`30.33% -> 44.67%`**, cuts mean price regret **`3.347% -> 2.324%`**, lifts EV coverage **`74.67% -> 85.20%`**, while still saving **`55.14%`** of calls (`882.1 ms` p95).
  - Static Top-5 outperforms fixed-$\varepsilon$ in short stationary windows (`₹12,138` vs. `₹11,655`), but lacks contractual exposure floors and degrades faster under supplier drift (`-21.96%` vs. `-19.02%`).

## Slide 10 — Engineering Quality, Rollout Roadmap & References
- **Verification:** `61/61` pytest tests passing + automated Playwright Chromium verification across all 5 roles & live TBO Sandbox UI + zero console/API errors + clean fresh-checkout synthetic execution without `.env`.
- **4-Phase Enterprise Rollout:** Phase 1 Prototype & Read-Only Sandbox *(Complete)* -> Phase 2 Shadow Mode & Doubly Robust Off-Policy Evaluation -> Phase 3 Destination Canary (`Adaptive Top-K`) -> Phase 4 Global Multi-Supplier Ramp.
- **Technical Grounding:** Chen et al. (ICML 2013, CMAB); Li et al. (WWW 2010); Dean & Barroso (CACM 2013); Ke et al. (NeurIPS 2017, LightGBM); Wang et al. (NeurIPS 2020, MiniLM); Li et al. (PVLDB 2021, Ditto); García-Ferrero et al. (EMNLP 2023); Dudík et al. (ICML 2011, DR-OPE).
- **Repository:** `https://github.com/NANIPRABHAS1302/tbo-routeiq`
