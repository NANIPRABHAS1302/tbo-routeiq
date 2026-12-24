# TBO RouteIQ — Final Project Report

**Project Title:** TBO RouteIQ — AI-Powered Multi-Supplier Optimization & Intelligent Travel Booking Platform  
**Competition:** VoyageHack 4.0 · Round 2 (TBO.com) · Track: Multi-Supplier Optimization  
**Team:** Catch Me If You Can — P. Lakshmi Narasimha Reddy & Chegireddy Pravallika Reddy  
**Disclosure:** All supplier performance, latency, profit, margin, and failover benchmarks are strictly `SYNTHETIC_PROTOTYPE_BENCHMARK` results (`30 seeds × 200 searches`) and not TBO.com production figures.

---

## 1. Executive Summary

B2B hotel aggregators must simultaneously minimize upstream supplier API cost and search tail latency, prevent commercially unsafe room merges, maximize realised net contribution under checkout failures, and provide seamless operational visibility across travelers, travel agents, hotel owners, administrators, and executives.

**TBO RouteIQ** delivers an end-to-end, reproducible prototype that combines:
- **Intelligent Multi-Supplier Routing (`16 → 4–5`):** LightGBM utility scoring + bounded/decaying $\varepsilon$-greedy exploration constrained by per-supplier RPM token buckets, circuit breakers, automatic `401/429` API key failover, and contractual minimum exposure floors.
- **Zero-False-Merge Commercial Room Deduplication:** 15-field hard commercial compatibility gate (`14` core fields + `payment_terms`) + negation, view-tier, and unknown-status guards before semantic similarity matching (**0 false merges** across `580` Phase 1 synthetic pairs and `58` independent Step 2 holdout pairs).
- **Conditional Expected Net Contribution Ranking & Minor-Unit Dynamic Occupancy Pricing:** Applies `failure_cost` strictly conditionally on booking attempts and computes authoritative server-side occupancy, child-age, meal-plan, extra-bed, and tax breakdowns in integer minor units.
- **Safe 1-Hop Revalidated Failover:** TTL backup cache that never auto-confirms stale quotes, enforces explicit `price_delta` consent, prevents duplicate bookings via `idempotency_key`, halts unsafe retries with `AMBIGUOUS_CHECK`, and links every transaction via `correlation_id`.
- **Consolidated Five-Role Web Platform:** Guest, Travel Agent, Hotel Owner (14 modules), Administrator, and Executive interfaces running directly on FastAPI + SQLite (`28` application tables, `1,651` hotels: `70` seeded + `1,581` curated Kaggle).

---

## 2. Measured Synthetic Benchmark Highlights (`30 Seeds × 200 Searches`)

From [data/outputs/metrics.json](../data/outputs/metrics.json) (two-sided Student-$t$ 95% CIs, $\text{df}=29$):

| Metric | `all_suppliers` (Throttled 16) | `routeiq_full` (ε=0.12) | `routeiq_decaying_eps` (0.20→0.03) |
| :--- | :---: | :---: | :---: |
| **Supplier Calls Saved %** | 0.00% | **68.75%** | **68.75%** |
| **Mean RPM Throttled Calls** | 23.5 | **0.0** | **0.0** |
| **Search p95 Latency (ms)** | 1,523.5 ms | **751.7 ms** [712.8, 790.6] | **748.1 ms** [710.0, 786.3] |
| **Supplier L2B (calls / book)** | 53.35:1 | **17.48:1** | **17.41:1** |
| **Realised Profit / 1k Searches** | ₹12,285.2 | ₹11,546.5 [10,983.0, 12,110.0] | **₹11,655.4** [11,073.6, 12,237.2] |
| **Realised Kept Margin %** | 28.54% | 27.89% | **28.00%** |
| **1-Hop Failover Recovery %** | 94.30% | 93.05% | **97.74%** |
| **Exact-Oracle Match %** | 99.95% | 65.82% | **66.42%** |
| **Cheapest-Offer Recall %** | 99.42% | 32.33% | **33.28%** |
| **False Room Merges (Phase 1 / Holdout)** | — | **0 / 580** & **0 / 58** | **0 / 580** & **0 / 58** |

**Key Ablation Takeaways:**
- Disabling 1-hop failover (`no_failover`) drops realised synthetic profit from `₹11,655.4` to `₹10,073.0 / 1k` (`-₹1,582.4 / 1k`).
- Disabling EV ranking (`no_ev_ranker`) drops realised synthetic profit to `₹8,158.7 / 1k` (`-₹3,496.7 / 1k`) and kept margin to `23.60%`.
- Disabling semantic similarity (`no_embeddings`) drops duplicate recall from `100%` to `51.9%`.
- Honest trade-off: `static_top_k` (using warm-up priors) achieves `₹12,137.7 / 1k` in short 200-search episodes without drift penalties, whereas `routeiq_decaying_eps` reduces post-drift profit loss (`-19.02%` vs. `-21.96%`), maintains contractual exposure floors (`SUP_06`, `SUP_11`), and halves p95 latency relative to 16-supplier broadcast.

---

## 3. System Capabilities & Verification Status

| Subsystem | Status | Verification Evidence |
| :--- | :---: | :--- |
| 16-Supplier Optimization Engine (`router`, `dedup`, `ranker`, `cache_failover`) | **VERIFIED** | 40/40 pytest + 30-seed frozen benchmark |
| Dynamic Occupancy Pricing (Minor Units, Child Age Bands, Anti-Double-Charge) | **VERIFIED** | Unit tests + Playwright live modal & booking check |
| Dual-Month Date-Range Calendar & Unified Guests/Rooms Selector | **VERIFIED** | Playwright E2E + backend ISO/capacity 422 tests |
| Transit Corridor Stopover Search (`POST /api/corridor-search`, 1,651 hotels) | **VERIFIED** | 4 corridors tested via Playwright (OSRM + fallback) |
| RouteIQ Travel Assistant & Nearby POIs (Haversine, GPS Denial, Demo Mode) | **VERIFIED** | Unit tests + Playwright GPS denial & simulated run |
| Persistent User-Scoped Notification Centre & Quiet Hours | **VERIFIED** | Cross-user 403 isolation + dedup tests + Playwright |
| 5-Role Auth (Argon2id, HttpOnly Sessions, CSRF, RBAC, WebAuthn Passkeys) | **VERIFIED** | Auth & RBAC pytest + Playwright 5-role verification |
| 14-Module Hotel Owner Portal & Transactional Room Allocation | **VERIFIED** | End-to-end Guest → Owner → Housekeeping → Review sync |
| Google OAuth/OIDC, Live Twilio SMS OTP, SMTP Password Recovery | **PENDING EXTERNAL CREDENTIALS** | Implemented & guarded (HTTP 503 / `configured: false` until `.env` configured) |

---

## 4. Architecture, Security & Submission Readiness

- **12 Architecture Diagrams & Animated GIFs:** Generated from actual source code under [docs/architecture/](architecture/) with interactive standalone viewer at [docs/architecture/index.html](architecture/index.html).
- **25 Verified Screenshots:** Captured under [docs/screenshots/](screenshots/) with zero browser console errors and zero failed API calls.
- **Repository Hygiene:** Zero hardcoded passwords/secrets in tracked files; `.env.example` contains placeholders only; `_local_logs/`, `routeiq.db`, and raw Kaggle `hotels.csv` excluded via `.gitignore`.
- **Rollout Plan:** Synthetic Prototype (Completed) → Shadow Mode with Doubly Robust OPE & Live Connectors → Destination Canary + Sightseeing Compatibility Schema → Global Multi-Region Ramp.
