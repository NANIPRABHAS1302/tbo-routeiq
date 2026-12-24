# TBO RouteIQ — VoyageHack 4.0 Round 2 Executive Pitch Deck (10 Slides)

> **Track:** Multi Supplier Optimization  
> **Team:** Catch Me If You Can — P. Lakshmi Narasimha Reddy & Chegireddy Pravallika Reddy  
> **Theme:** High-Contrast Dark Enterprise Travel-Tech (`#080B12` Obsidian, `#E11D48` Crimson, `#F59E0B` Amber)  
> **Benchmark Label:** **Synthetic Prototype Benchmark (30 seeds × 200 searches, 95% Student-t CIs)** — *Not TBO production metrics.*  
> **Interactive 16:9 Presentation & PDF Export:** Open `docs/pitch_deck.html` in Chrome/Edge (arrow keys to navigate, **Export PDF** for 10-page 16:9 slides).

---

## Slide 1 — Title
**TBO RouteIQ: Multi-Supplier Hotel Orchestration Engine**  
*Ask only the suppliers worth asking, never merge incompatible rooms, and recover on failure.*

- **Headline KPI Strip** *(Synthetic Prototype Benchmark · 30 seeds × 200 searches, 95% Student-t CIs)*:
  - **68.8%** Supplier Calls Saved (`0.0` RPM throttles vs. `23.5` on All-16)
  - **748 ms** Search p95 Latency (`routeiq_decaying_eps`, **-50.9%** vs. `1,524 ms` All-16)
  - **0 / 580 + 0 / 58** False Room Merges (`100%` P / `100%` R on Phase 1 + Step 2 holdout)

---

## Slide 2 — The Problem & OTA Gaps
Unbounded 16+ supplier fan-out per search creates compounding latency, margin, and trust failures:

| Failure Mode | Legacy OTA Pattern (MMT / Goibibo) | TBO RouteIQ Architectural Fix |
|---|---|---|
| **Slow Fan-Out & High L2B** | Queries all 16+ suppliers (`53.4:1` Supplier L2B, `1,524 ms` p95, `23.5` throttles/seed) | LightGBM + decaying ε-greedy Top 4–5 + RPM token buckets |
| **Unsafe Room Merges** | Fuzzy titles merge Non-Ref / No-Balcony / Unknown status with Refundable BB | 14-field + `payment_terms` hard gate + negation/view-tier/unknown-status guards |
| **Hidden Fees & Price Jumps** | Ex-tax teaser fares or silent checkout/failover repricing | Tax-inclusive totals + explicit upward/downward `price_delta` consent |
| **Overbooking / Checkout Failure** | Hard drop-off forcing customer back to search | TTL backup cache + strict 1-hop live-revalidated failover |
| **Double Charges on Timeouts** | Blind gateway retries during ambiguous primary or backup timeouts | Strict `idempotency_key` + `AMBIGUOUS_CHECK` on primary & backup timeouts |

---

## Slide 3 — Solution Overview (Hotels-First)
**Single FastAPI Application · Three Scoped Enterprise Roles (`b2c`, `admin`, `executive`):**

1. **Travel Agent Portal (`b2c`):** 70 synthetic 1★–5★ hotels across India states/mandals (AP: Anantapur/Tirupati, Telangana, Karnataka, Goa, Maharashtra + Dubai & Singapore), live 16 → Top-K routing trace, Leaflet/OSM Map View (offline fallback), side-by-side comparison, Terms modal, and Smart Checkout Failover Drawer.
2. **Admin / Ops Console (`admin`):** 16-supplier live RPM/circuit-breaker/key-health matrix (zero raw secrets), Routing/Dedup/EV Inspectors, Controlled Fault Simulator + Active Demo Telemetry, `correlation_id` event timeline, and Pydantic HTTP `422` Guardrails Config Editor.
3. **Executive Hub (`executive`):** Powered strictly by `GET /api/metrics` (`data/outputs/metrics.json`), 4-pillar KPI cards (Realised Profit/1k, Realised Kept Margin %, Exact-Oracle %, Cheapest Recall %, separate RPM throttles), 7-baseline & 4-ablation charts, 16-supplier heatmap, OTA Gap Matrix, and 4-phase rollout roadmap.

---

## Slide 4 — System Architecture
*(Embedded clean inline SVG pipeline diagram in `docs/pitch_deck.html`)*

```text
3-Role Web UI (b2c / admin / executive)
  -> FastAPI Gateway (Scoped Role Checks + Pydantic HTTP 422 + 70-Hotel SQLite Catalog)
  -> LightGBM + Decaying ε-Greedy Router (Warm-up Priors + RPM Buckets + Circuit Breakers + Contract Floors + 401/429 Key Failover)
  -> 14-Field + payment_terms + Unknown-Status Gate + Negation/View-Tier Guard + Similarity Dedup
  -> Conditional EV Ranker (Margin Floor + Price Cap; Penalty in rank_score Only)
  -> TTL Backup Cache + Strict 1-Hop Revalidated Failover + Correlation-ID Audit Log
```

---

## Slide 5 — Intelligent Routing & Commercially Safe Deduplication
- **Set-Aware Top 4–5 of 16 Routing:** LightGBM + decaying ε-greedy (`0.20 → 0.03` floor) excludes RPM-throttled and circuit-open suppliers first while honoring contractual minimum exposure floors.
- **Exact Deduplication Gate Rule ("When in doubt, don't merge"):**
  $$D(a, b) = 1 \iff H(a, b) = 1 \;\land\; N(a, b) = 0 \;\land\; \operatorname{sim}(a, b) \ge \tau$$
  - $H(a,b) = 1$: Exact match across **14 hard commercial attributes** + **`payment_terms`**; any unknown/missing field (`None`, `"unknown"`, `""`, `"n/a"`) is rejected.
  - $N(a,b) = 0$: Blocks negation traps (*Balcony vs. No Balcony*, *Non-Smoking vs. Smoking*, *Non-Refundable vs. Refundable*, *No Breakfast*), view-quality conflicts (*Full vs. Partial Ocean View*), and room-tier conflicts.
  - **Verified Safety:** **0/580** Phase 1 pairs + **0/58** independent Step 2 holdout (**100% precision**, **100% recall**).

---

## Slide 6 — Conditional EV Ranking & Strict 1-Hop Failover
- **Conditional Expected Net Contribution (`src/routeiq/ranker.py`):**
  $$\text{BaseEV} = P_{\text{book}} \cdot \bigl((1 - p_{\text{fail}}) \cdot (\text{sell\_price} - \text{net\_cost} - \text{fees} - \text{cancel\_loss}) - p_{\text{fail}} \cdot \text{failure\_cost}\bigr)$$
  - Zero negative penalty for unbooked offers (`P_book = 0`); soft `premium_penalty` applied to `rank_score` only, never subtracted from reported EV.
- **Hardened Checkout Reliability (`src/routeiq/cache_failover.py`):**
  - Never auto-confirms from cache; TTL backup holds offer fingerprints & policy snapshots.
  - Strict 1-hop failover: if backup fails → safe `FAILED` stop (never hops to backup #2); if backup times out ambiguously → `AMBIGUOUS_CHECK` (zero silent re-booking); if backup reprices up or down → explicit `price_delta` consent gate.

---

## Slide 7 — Live 3-Role Platform Showcase
*(3-Column Screenshot Grid — capture live from `http://127.0.0.1:8000/`)*
1. **Travel Agent Portal:** 1★–5★ India hotel cards (Representative Synthetic Imagery) + 16→5 supplier trace + Leaflet OSM Map View.
2. **Live Checkout & Failover Drawer:** Primary failure → strict 1-hop backup revalidation → `price_delta` consent + `idempotency_key` + printable receipt.
3. **Admin / Ops Console:** Matching `correlation_id` event timeline + 16-supplier RPM/circuit/key matrix + Active Demo Telemetry.

---

## Slide 8 — Verified Synthetic Benchmarks *(30 Seeds × 200 Searches, 95% Student-t CIs)*
*(Left: table from `data/outputs/metrics.json` · Right: Executive Hub chart screenshot)*

| Strategy / Ablation | Calls Saved % | RPM Thr | p95 ms | Realised Profit / 1k | Realised Mgn % | Exact Oracle / Note |
|---|---:|---:|---:|---:|---:|---|
| `oracle_unthrottled_16` | 0.0% | 0.0 | 1,539 | ₹12,288 | 28.53% | `100%` exact · `53.7:1` L2B |
| `all_suppliers` (throttled) | 0.0% | **23.5** | 1,524 | ₹12,285 | 28.54% | `53.4:1` L2B · throttled |
| `static_top_k` (warm-up) | 68.8% | 0.0 | 779 | ₹12,138 | 28.66% | `85.2%` exact · `-22.0%` drift |
| `random_k` (5) | 68.8% | 0.0 | 1,027 | ₹10,473 | 25.96% | `31.9%` exact |
| `price_only_ranker` (5) | 68.8% | 0.0 | 779 | ₹8,933 | 25.58% | `11.3%` exact |
| **`routeiq_full` (ε=0.12)** | **68.8%** | **0.0** | **752** | **₹11,547** | **27.89%** | `65.8%` exact · `17.5:1` L2B · `93.0%` FO |
| **`routeiq_decaying_eps`** | **68.8%** | **0.0** | **748** | **₹11,655** | **28.00%** | `66.4%` exact · `17.4:1` L2B · `97.7%` FO |
| Ablation: `no_failover` | 68.8% | 0.0 | 752 | **₹10,073** | **26.45%** | **-₹1,474/1k** · `0.0%` FO rec |
| Ablation: `no_ev_ranker` | 68.8% | 0.0 | 752 | **₹8,159** | **23.60%** | **-₹3,388/1k** · `8.8%` exact |
| Ablation: `no_embeddings` | 68.8% | 0.0 | 742 | ₹11,547 | 27.89% | **`51.9%` dup recall** |

---

## Slide 9 — Transparent Trade-Offs & Business Impact
- **Honest Audit (`docs/BENCHMARK_AUDIT.md`):**
  - **Call savings (`68.8%`) vs. Exact-Oracle (`66.4%`) & Cheapest-Offer Recall (`33.3%`):** Querying 5 of 16 suppliers naturally trades off absolute cheapest-offer recall, directly motivating Phase 2 **Adaptive Top-K**.
  - **Supplier L2B (`17.4:1`) vs. Customer L2B (`~3.4:1`):** Reported L2B is outbound supplier calls per confirmed booking (down **67.4%** vs. `53.4:1`), distinct from customer searches per booking (~29.3% conversion).
  - **Decaying ε vs. Warm-Up Static:** Decaying ε (`0.20→0.03`) beats fixed `0.12` (+₹109/1k realised profit, +2.94 pp better drift retention vs. `no_bandit`), while warm-up `static_top_k` still leads in steady-state profit because RouteIQ honors contractual floors & exploration.
- **Monthly Value Formula (Production Framework):**
  $$\text{Monthly Value} = (\text{Recovered Bookings} \times \text{Net Contribution}) + (\text{Supplier Calls Saved} \times \text{Unit API Cost}) - \text{Infra Cost}$$

---

## Slide 10 — 4-Phase Rollout & Sightseeing Extension
1. **Phase 1 — Synthetic Prototype (Done):** `30/30` pytest tests passing, `0/580` + `0/58` holdout false merges, 30-seed × 200-search 95% CI benchmark, and 3-Role Web Platform.
2. **Phase 2 — Shadow Mode:** Plug live **TBO / Hotelbeds** connectors behind existing router/RPM/key interfaces; add **Sightseeing compatibility schema** (attraction, time-slot, transfers) and `payment_terms` production gate expansion.
3. **Phase 3 — Destination Canary:** Route 5–10% live traffic in Bengaluru, Goa & Dubai with hard margin floors and instant circuit fallback.
4. **Phase 4 — Global Ramp:** Adaptive Top-K + contractual exposure floors globally (`p95 < 900 ms`, `0` double bookings).

**GitHub:** https://github.com/NANIPRABHAS1302/tbo-routeiq
