# TBO RouteIQ — VoyageHack 4.0 Round 2 Executive Pitch Deck (10 Slides)

> **Project:** TBO RouteIQ — AI-Powered Multi-Supplier Optimization & Intelligent Travel Booking Platform  
> **Track:** Multi-Supplier Optimization  
> **Team:** Catch Me If You Can — P. Lakshmi Narasimha Reddy & Chegireddy Pravallika Reddy  
> **Theme:** High-Contrast Dark Enterprise Travel-Tech (`#080B12` Obsidian, `#E11D48` Crimson, `#F59E0B` Amber)  
> **Benchmark Label:** **SYNTHETIC_PROTOTYPE_BENCHMARK (`30 seeds × 200 searches`, `25 warm-up/seed`, 95% Student-$t$ CIs)** — *Not TBO production metrics.*  
> **Interactive 16:9 Presentation & PDF Export:** Open `docs/pitch_deck.html` in Chrome/Edge (arrow keys to navigate, **Export PDF** for 10-page 16:9 slides).

---

## Slide 1 — Title
**TBO RouteIQ — AI-Powered Multi-Supplier Optimization & Intelligent Travel Booking Platform**  
*Ask only the suppliers worth asking, never merge incompatible rooms, and recover on failure.*

- **Headline KPI Strip** *(SYNTHETIC_PROTOTYPE_BENCHMARK · `routeiq_decaying_eps`, `30 seeds × 200 searches`, 95% Student-$t$ CIs)*:
  - **68.75%** Supplier Calls Saved (`0.0` RPM throttles vs. `23.5` on throttled `all_suppliers`)
  - **748.1 ms** `[710.0, 786.3]` Search p95 Latency (**-50.9%** vs. `1,523.5 ms` All-16)
  - **97.74%** 1-Hop Failover Recovery · **0 / 580 + 0 / 58** False Room Merges (`100%` P / `100%` R)

---

## Slide 2 — The Problem & OTA Gaps
Unbounded 16+ supplier fan-out per search creates compounding latency, margin, and trust failures:

| Failure Mode | Legacy OTA Pattern (MMT / Goibibo) | TBO RouteIQ Architectural Fix |
|---|---|---|
| **Slow Fan-Out & High L2B** | Queries all 16+ suppliers (`53.35:1` Supplier L2B, `1,523.5 ms` p95, `23.5` throttles/seed) | LightGBM + decaying ε-greedy Top 4–5 + RPM token buckets (`17.41:1` L2B, `0.0` throttles) |
| **Unsafe Room Merges** | Fuzzy titles merge Non-Ref / No-Balcony / Unknown status with Refundable BB | 15-field (`14` core + `payment_terms`) hard gate + negation/view-tier/unknown-status guards |
| **Hidden Fees & Price Jumps** | Ex-tax teaser fares or silent checkout/failover repricing | Authoritative minor-unit occupancy pricing + explicit `price_delta` consent |
| **Overbooking / Checkout Failure** | Hard drop-off forcing customer back to search | TTL backup cache + strict 1-hop live-revalidated failover (`97.74%` recovery) |
| **Double Charges on Timeouts** | Blind gateway retries during ambiguous primary or backup timeouts | Strict `idempotency_key` + `AMBIGUOUS_CHECK` on primary & backup timeouts |

- **Price-Only Leakage:** Sorting strictly by lowest price loses **-₹2,722.4 / 1k searches** in realised synthetic profit (`₹8,933.0` vs. `₹11,655.4` for `routeiq_decaying_eps`).

---

## Slide 3 — Solution Overview (Five-Role Platform)
**Single FastAPI Application · 77 OpenAPI Endpoints · 28 SQLite Tables · 1,651 Hotels (`70` Seeded + `1,581` Curated Kaggle):**

1. **Guest & Travel Agent Portals:** Dual-month date-range calendar, unified Guests & Rooms occupancy selector (`1–30A, 0–15C, 1–10R`), authoritative minor-unit occupancy/child-age pricing, live `16 → 5` supplier trace, Transit Corridor Stopover Search (`POST /api/corridor-search`, OSRM + Leaflet Map View), optional Travel Assistant, persistent Notification Centre, and 1-hop Failover Checkout.
2. **Hotel Owner Portal (14 Modules):** Property-isolated inventory, AC/Non-AC & amenities, transactional `BEGIN IMMEDIATE` room allocation, availability calendar, maintenance blocks, auto-created post-checkout housekeeping, dining/meal tariffs, occupancy pricing rules, and verified review replies.
3. **Administrator & Executive Hubs:** Admin governance (user/property approvals, 16-supplier RPM/circuit/key-health matrix, fault simulator, `correlation_id` timeline, HTTP `422` routing config) + read-only Executive Hub rendering `GET /api/metrics` (`data/outputs/metrics.json`) with 4-pillar CIs and Chart.js comparisons.

---

## Slide 4 — System Architecture
*(Embedded clean inline SVG pipeline diagram in `docs/pitch_deck.html` + 12 animated GIFs & offline viewer at `docs/architecture/index.html`)*

```text
5-Role Web UI (Guest · Agent · Owner · Admin · Exec | HTML5 / ES Modules / Leaflet / Chart.js)
  -> FastAPI Gateway (77 OpenAPI Paths · Argon2id / HttpOnly Sessions / CSRF / RBAC · HTTP 422 · 28 SQLite Tables · 1,651 Hotels)
  -> LightGBM + Decaying ε-Greedy Router (Warm-up Priors · RPM Token Buckets · Circuit Breakers · Contract Floors · 401/429 Key Failover)
  -> 15-Field Hard Commercial Gate (14 Core + payment_terms) + Negation/View/Unknown Guard + Similarity Dedup
  -> Conditional EV Ranker + Authoritative Minor-Unit Dynamic Occupancy Pricing
  -> TTL Backup Cache + Strict 1-Hop Revalidated Failover + Correlation-ID Audit Log -> 30-Seed metrics.json
```

---

## Slide 5 — Intelligent Routing & Commercially Safe Deduplication
- **Set-Aware Top 4–5 of 16 Routing:** LightGBM + decaying ε-greedy (`0.20 → 0.03` floor) excludes RPM-throttled and circuit-open suppliers first while honoring contractual minimum exposure floors (`SUP_06` ≥ 12%, `SUP_11` ≥ 8%).
- **Exact Deduplication Gate Rule ("When in doubt, don't merge"):**
  $$D(a, b) = 1 \iff H(a, b) = 1 \;\land\; N(a, b) = 0 \;\land\; \operatorname{sim}(a, b) \ge \tau$$
  - $H(a,b) = 1$: Exact match across **14 hard commercial attributes** + **`payment_terms`**; any unknown/missing field (`None`, `"unknown"`, `""`, `"n/a"`) is rejected.
  - $N(a,b) = 0$: Blocks negation traps (*Balcony vs. No Balcony*, *Non-Smoking vs. Smoking*, *Non-Refundable vs. Refundable*, *No Breakfast*), view-quality conflicts (*Full vs. Partial Ocean View*), and room-tier conflicts.
  - **Verified Safety:** **0/580** Phase 1 pairs + **0/58** independent Step 2 holdout (**100% precision**, **100% recall**).

---

## Slide 6 — Conditional EV Ranking, Minor-Unit Pricing & 1-Hop Failover
- **Conditional Expected Net Contribution (`src/routeiq/ranker.py`):**
  $$\text{BaseEV} = P_{\text{book}} \cdot \bigl((1 - p_{\text{fail}}) \cdot (\text{sell\_price} - \text{net\_cost} - \text{fees} - \text{cancel\_loss}) - p_{\text{fail}} \cdot \text{failure\_cost}\bigr)$$
  - Zero negative penalty for unbooked offers (`P_book = 0`); soft `premium_penalty` applied to `rank_score` only, never subtracted from reported EV.
  - **+30.5% Realised Profit (+₹2,722.4 / 1k searches)** and **+41.6% Base EV (+₹3,127.8 / 1k)** vs. `price_only_ranker`.
- **Hardened Checkout Reliability (`src/routeiq/cache_failover.py`) & Authoritative Pricing (`pricing.py`):**
  - Integer minor-unit occupancy, child-age band, meal, extra-bed & tax calculations with anti-double-charge protection.
  - Never auto-confirms from cache; strict 1-hop failover (`97.74%` recovery on `routeiq_decaying_eps`); explicit `price_delta` consent; strict `idempotency_key` & `AMBIGUOUS_CHECK` on primary and backup timeouts.

---

## Slide 7 — Live Platform Showcase (Verified Phase 4 Screenshots)
Embedded genuine Playwright Chromium screenshots (`docs/screenshots/`):
- ![Supplier Routing](screenshots/07_supplier_routing.png) — **Travel Agent Portal & 16 → 5 Supplier Trace**
- ![Failover Recovery](screenshots/10_failover_recovery.png) — **Live Checkout & 1-Hop Failover Drawer**
- ![Route Planner](screenshots/11_route_planner.png) — **Transit Corridor Route Planner (`1,651` Hotels · OSRM + Leaflet)**
- ![Admin Console](screenshots/21_admin_console.png) — **Admin Operations Console & Config Guardrails**

---

## Slide 8 — Verified Synthetic Benchmarks *(30 Seeds × 200 Searches, 95% Student-t CIs)*
*(Left: exact table from `data/outputs/metrics.json` · Right: `screenshots/24_executive_dashboard.png`)*

| Strategy / Ablation | Calls Saved % | RPM Thr | p95 ms | Realised Profit / 1k | Kept Mgn % | Exact Oracle / Note |
|---|---:|---:|---:|---:|---:|---|
| `oracle_unthrottled_16` | 0.00% | 0.0 | 1,538.9 | ₹12,288.0 | 28.53% | `100.0%` exact · `53.73:1` L2B |
| `all_suppliers` (throttled 16) | 0.00% | **23.5** | 1,523.5 | ₹12,285.2 | 28.54% | `53.35:1` L2B · throttled |
| `static_top_k` (warm-up priors) | 68.75% | 0.0 | 778.9 | ₹12,137.7 | 28.66% | `85.23%` exact · `-21.96%` drift |
| `random_k` (5) | 68.75% | 0.0 | 1,027.3 | ₹10,472.6 | 25.96% | `31.88%` exact · `17.86:1` L2B |
| `price_only_ranker` (5) | 68.75% | 0.0 | 778.9 | ₹8,933.0 | 25.58% | `11.30%` exact · `19.36:1` L2B |
| **`routeiq_full` (ε=0.12)** | **68.75%** | **0.0** | **751.7** | **₹11,546.5** | **27.89%** | `65.82%` exact · `17.48:1` L2B · `93.05%` FO |
| **`routeiq_decaying_eps` (0.20→0.03)** | **68.75%** | **0.0** | **748.1** | **₹11,655.4** | **28.00%** | `66.42%` exact · `17.41:1` L2B · `97.74%` FO |
| Ablation: `no_failover` | 68.75% | 0.0 | 751.7 | **₹10,073.0** | **26.45%** | **-₹1,582.4/1k** · `0.00%` FO rec |
| Ablation: `no_ev_ranker` | 68.75% | 0.0 | 751.7 | **₹8,158.7** | **23.60%** | **-₹3,496.7/1k** · `8.82%` exact |
| Ablation: `no_embeddings` | 68.75% | 0.0 | 741.7 | ₹11,546.5 | 27.89% | **`51.9%` dup recall** |

![Executive Dashboard](screenshots/24_executive_dashboard.png)

---

## Slide 9 — Transparent Trade-Offs & Business Impact
- **Honest Audit (`docs/BENCHMARK_AUDIT.md`):**
  - **Call savings (`68.75%`) vs. Exact-Oracle (`66.42%`) & Cheapest-Offer Recall (`33.28%`):** Querying 5 of 16 suppliers naturally trades off absolute cheapest-offer recall, directly motivating Phase 2 **Adaptive Top-K**.
  - **Supplier L2B (`17.41:1`) vs. Customer L2B (`~3.41:1`):** Reported L2B is outbound supplier calls per confirmed booking (down **67.4%** vs. `53.35:1`), distinct from customer searches per booking (`29.32%` conversion).
  - **Decaying ε vs. Warm-Up Static:** Decaying ε (`0.20→0.03`) beats fixed `0.12` (`+₹108.9/1k` realised profit, `+2.94 pp` better drift retention vs. `no_bandit`), while warm-up `static_top_k` leads steady-state profit because RouteIQ enforces contractual exposure floors (`SUP_06`, `SUP_11`) & exploration.
- **Monthly Value Formula (Production Framework):**
  $$\text{Monthly Value} = (\text{Recovered Bookings} \times \text{Net Contribution}) + (\text{Supplier Calls Saved} \times \text{Unit API Cost}) - \text{Infra Cost}$$

---

## Slide 10 — 4-Phase Rollout & Sightseeing Extension
1. **Phase 1 — Verified Prototype (Done):** **`40/40` pytest tests** + **`19/19` Playwright E2E checks** (`0` console/API errors), **`28` SQLite tables**, **`77` OpenAPI endpoints**, **`1,651` hotels**, `0/580` + `0/58` holdout false merges, 12 animated architecture diagrams, and 25 screenshots.
2. **Phase 2 — Shadow Mode:** Plug live **TBO / Hotelbeds** connectors behind existing router/RPM/key interfaces; run Doubly Robust Off-Policy Evaluation (Dudík et al., ICML 2011); enable live Google OIDC / Twilio SMS / SMTP; add **Sightseeing compatibility schema** (attraction, time-slot, transfers).
3. **Phase 3 — Destination Canary:** Route 5–10% live traffic in Bengaluru, Goa & Dubai with hard margin floors and instant circuit-breaker fallback.
4. **Phase 4 — Global Ramp:** Adaptive Top-K + global contractual exposure floors (`p95 < 900 ms`, `0` double bookings).

**GitHub:** https://github.com/NANIPRABHAS1302/tbo-routeiq
