# TBO RouteIQ — Final Project Report

**Official Title:** TBO RouteIQ — AI-Powered Multi-Supplier Inventory Consolidation, Product Matching & Intelligent Ranking  
**Tagline:** *One Inventory. Smarter Matching. Better Booking Decisions.*  
**Event:** TBO VoyageHack 4.0 — Round 2 | **Track:** Multi Supplier Optimization  
**Team:** Catch Me If You Can — P. Lakshmi Narasimha Reddy & Chegireddy Pravallika Reddy  
**Repository:** https://github.com/NANIPRABHAS1302/tbo-routeiq

---

## 1. Executive Summary

B2B travel distribution platforms like TBO aggregate overlapping hotel and sightseeing inventory from dozens of upstream suppliers. Broadcasting every customer search to all suppliers causes severe **Look-to-Book (L2B)** pressure, long-tail latency, RPM throttling, duplicate property/tour listings, commercially dangerous room merges (e.g., merging Room-Only with Breakfast or Non-Refundable with Refundable), price-only ranking traps that pick fragile suppliers, and checkout failures or double-charges on ambiguous timeouts.

**TBO RouteIQ** is a full-stack, multi-role **Multi-Supplier Inventory Consolidation, Product Matching & Intelligent Ranking** platform engineered across Hotels and Sightseeing using **FastAPI (`100` OpenAPI paths), SQLite (`38` application tables), LightGBM, Rapidfuzz, Argon2id, and a framework-free Vanilla ES-Module Web SPA (`5` RBAC roles)**.

---

## 2. Core Technical Innovations

1. **Contextual Multi-Supplier Routing (`16 -> 5`):** LightGBM + bounded decaying $\varepsilon$-greedy router (`0.20 -> 0.03`) enforces per-supplier RPM token buckets, failure circuit breakers, automatic primary-to-secondary API key failover (`401`/`429`), and contractual minimum exposure floors (`SUP_06`, `SUP_11`).
2. **Commercially Safe Entity & Offer Matching:**
   - *Hotel Property Entity Resolution (`property_matcher.py`):* Hard cross-country, Haversine distance, and chain-branch vetoes + `REVIEW_REQUIRED` flagging on conflicting GIATA IDs -> **`F1 = 1.00`**, `92.31%` 3-class exact accuracy (`n=13`).
   - *Room Deduplication (`dedup.py`):* **14+ hard commercial compatibility gates** (including `payment_terms` and unknown-status guards) + **negation/near-miss guards** strictly BEFORE semantic similarity -> **`0` false merges across `580` Phase 1 + `58` Step 2 independent holdout pairs (`100%` P / `100%` R)**.
   - *Sightseeing Matching (`sightseeing_matcher.py`):* Hard compatibility gates on transfer inclusion, meal inclusion, duration, access type, and cancellation across `30` attractions / `90` products / `150` synthetic offers -> **`F1 = 1.00`** (`n=13`).
3. **Content & Image Enrichment:** Multi-supplier provenance-tracked field merging raises fixture completeness **`70.84% -> 95.84%` (+25.00 pp)**; exact **SHA-256** deduplication is strictly separated from perceptual **dHash** near-duplicate detection and low-resolution flagging (**`100%`** accuracy, `n=5`).
4. **Dual Ranking Architecture:**
   - *Internal Supplier Ranker (`ranker.py`):* Conditional Expected Net Contribution $\text{EV} = P_{\text{book}}[(1-p_{\text{fail}})(P_{\text{sell}} - C_{\text{net}} - F - L) - p_{\text{fail}} C_{\text{fail}}]$ with margin-floor and price-cap guardrails (never penalizing unbooked offers).
   - *Customer Listing Ranker (`listing_ranker.py`):* Transparent multi-factor traveler utility scoring achieving **`NDCG@10 = 0.9061`**, **`P@5 = 0.9450`** on independent latent-utility ground truth (`40 queries × 15 items`) vs. Price-Only (`0.8245 / 0.9050`).
5. **Dynamic Occupancy Pricing & Checkout Failover:** Integer minor-unit occupancy/child-age/multi-room/meal/tax pricing (`pricing.py`), TTL backup offer store, strict **1-hop revalidated failover**, explicit `price_delta` consent, `idempotency_key` deduplication, `AMBIGUOUS_CHECK` timeout reconciliation, and `correlation_id` Ops audit tracing (`cache_failover.py`).
6. **Official TBO Hotel API v2.1 Read-Only Sandbox Integration:** Isolated `src/routeiq/integrations/` layer validated live against `api.tbotechnology.in/TBOHolidays_HotelAPI` (`1,137` IN cities, `4,674` Bengaluru codes, `15` normalized hotels / `69` room offers in `USD`, `booking_enabled = False`, zero silent synthetic substitution).

---

## 3. Summary of Verified Results (Four Strictly Separated Sources)

| Evidence Source | Headline Verified Metrics |
|---|---|
| **A. Frozen 30-Seed Synthetic Benchmark** (`data/outputs/metrics.json`, `30×200`, 95% Student-$t$ CIs) | `routeiq_decaying_eps`: **`68.75%`** calls saved, **`0.0`** RPM throttles (vs. `23.5` throttled All-16), Search p95 **`748.1 ms [710.0, 786.3]`** (-50.9%), Realised Profit **`₹11,655.4/1k [11,073.6, 12,237.2]`** (+₹2,722/1k vs. Price-Only), Kept Margin **`28.00%`**, Supplier L2B **`17.41:1`** (vs. `53.35:1`), 1-Hop Failover **`97.74% [95.50%, 99.99%]`**. |
| **B. Phase 3.6 Price Competitiveness** (`data/outputs/phase_3_6/evaluation.json`, `10×150`) | `experimental_adaptive_top_k` (`K=5->8`): lifts cheapest-equivalent recall **`30.33% -> 44.67%`**, cuts mean price regret **`3.347% -> 2.324%`**, lifts EV coverage **`74.67% -> 85.20%`**, while saving **`55.14%`** of calls (`882.1 ms` p95). |
| **C. Phase 3.6 Matching, Enrichment & Ranking** (`data/outputs/phase_3_6/evaluation.json`) | Room Dedup: **`0/638`** false merges (`100%` P/R); Property ER: **`F1 = 1.00`**; Sightseeing Matching: **`F1 = 1.00`**; Content Enrichment: **`70.84% -> 95.84%`**; Image Dedup: **`100%`**; Independent Listing Ranking: **`NDCG@10 = 0.9061`**, **`P@5 = 0.9450`**. |
| **D. Official TBO Hotel API v2.1 Read-Only Sandbox** | Live Bengaluru verification: **`1,137`** IN cities, **`4,674`** Bengaluru codes, **`15`** normalized hotels / **`69`** offers (`USD`, `2,762.2 ms`), `100%` availability & cancellation coverage, `0%` payment terms preserved as `Unknown`, `READ-ONLY · BOOKING DISABLED`. |

---

## 4. Platform Scope, Testing & Rollout Readiness

- **Data Catalog:** `1,651` hotels (`70` synthetic 1★–5★ India/UAE/SG + `1,581` curated real-world Kaggle TBO Hotels records across 40+ Indian cities & global hubs) + `30` synthetic sightseeing attractions / `90` products / `150` offers + Transit Corridor Stopover Search (`POST /api/corridor-search`).
- **Five Authenticated RBAC Roles:** Guest, Travel Agent, Hotel Owner (supporting PMS inventory workspace with strict property isolation), Administrator, and Executive — secured via `argon2-cffi` password hashing and HttpOnly session cookies.
- **Verification:** `61/61` pytest tests passing, `pip check` clean, fresh isolated checkout verified in `SYNTHETIC` mode without `.env`, automated Playwright Chromium verification across all roles & live read-only TBO Sandbox UI, and `15` architecture diagrams (`.mmd`, `.svg`, `.png`, animated `.gif`, and interactive offline viewer `docs/architecture/index.html`).
- **4-Phase Production Rollout:** Prototype & Read-Only Sandbox -> Shadow Mode + Doubly Robust Off-Policy Evaluation -> Destination Canary (`Adaptive Top-K`) -> Global Multi-Supplier Ramp.
