# TBO RouteIQ — Anticipated Judge Q&A

**Team:** Catch Me If You Can — P. Lakshmi Narasimha Reddy & Chegireddy Pravallika Reddy

---

### Q1. Are the 68.75% call savings and 748 ms latency measured from live TBO production traffic?
**Answer:** No—and we label this explicitly everywhere in the UI, README, and reports. The 16-supplier routing, latency, profit, and failover numbers come from our reproducible **30-seed × 200-search synthetic prototype benchmark** (`data/outputs/metrics.json`, Student-$t$ 95% CIs). Our live **Official TBO Hotel API v2.1 Sandbox** validation is reported in its own separate section (`1,137` IN cities, `4,674` Bengaluru codes, `15` normalized hotels / `69` offers in `USD`), and we never compute 16-supplier savings from a single aggregated TBO feed.

### Q2. Why did `static_top_k` score slightly higher raw profit (`₹12,137.7`) than `routeiq_decaying_eps` (`₹11,655.4`) in the 30-seed benchmark?
**Answer:** We audited this honestly instead of hiding or tuning it away. In short 200-search runs, `static_top_k` pays zero exploration tax and ignores contractual minimum exposure floors (`SUP_06`, `SUP_11`). `routeiq_decaying_eps` intentionally pays a small decaying exploration budget (`0.20 -> 0.03`) plus contractual floor compliance, which gives **faster p95 latency (`748.1 ms` vs. `778.9 ms`)**, **better supplier-drift resilience (`-19.02%` vs. `-21.96%`)**, and **`97.74%` 1-hop failover recovery**.

### Q3. Why is cheapest-offer recall around 30–33% for K=5, and how do you improve price competitiveness?
**Answer:** When 16 suppliers experience idiosyncratic price shocks, selecting any 5 suppliers has a $5/16 = 31.25\%$ baseline probability of containing the cheapest supplier; moreover, our EV ranker deliberately prefers higher-reliability, higher-contribution offers over fragile low-margin cheapest offers. In Phase 3.6, we evaluated an **Experimental Adaptive Top-K (`K=5->8`)** strategy across `10 seeds × 150 identical searches`: it lifts cheapest-equivalent recall from **`30.33% -> 44.67%`**, cuts mean price regret by **30.6%** (`3.347% -> 2.324%`), and lifts EV coverage to **`85.20%`**, while still saving **`55.14%`** of calls.

### Q4. How do you guarantee room and sightseeing deduplication won't merge incompatible offers?
**Answer:** Semantic similarity never gets to override commercial terms. In `src/routeiq/dedup.py`, **14+ hard commercial compatibility attributes** (including `meal_plan`, `refundable`, `cancel_deadline_hrs`, `bed_type`, `view`, `smoking`, `accessible`, `currency`, `tax_inclusive`, and `payment_terms`) plus explicit **negation and unknown-status guards** execute *first*. If either offer has an unknown commercial term while the other is known, or if negation polarity conflicts (`"non-refundable"` vs. `"refundable"`), they cannot merge. Across `580` Phase 1 pairs + `58` independent Step 2 holdout pairs, we measured **0 false merges (100% precision, 100% recall)**. Sightseeing uses the same hard-gate architecture on transfers, meals, duration, access type, and cancellation (**F1 = 1.00**).

### Q5. Why didn't you run live `Book` or `PreBook` against the TBO Sandbox?
**Answer:** By deliberate safety engineering. Our official TBO integration is strictly **read-only** (`CityList`, `TBOHotelCodeList`, `Hoteldetails`, `Search`) with `booking_enabled = False` enforced in both backend and UI. Transactional checkout, 1-hop failover, `price_delta` consent, `idempotency_key` deduplication, and `AMBIGUOUS_CHECK` timeout reconciliation are verified cleanly in our synthetic checkout engine without risking unintended sandbox reservations.

### Q6. How do you prevent double-charging occupancy or meals on external TBO Sandbox rates?
**Answer:** In `src/routeiq/pricing.py` and `src/routeiq/integrations/normalizer.py`, external supplier quotes that already bundle occupancy, meals, and taxes into an authoritative `TotalFare` are never re-multiplied by local synthetic surcharges. Local property-specific minor-unit pricing (`base + extra_adult + child_age_slab + meal + tax`) applies strictly to direct PMS/synthetic room rate plans.

### Q7. How does RouteIQ prevent double bookings on supplier timeouts?
**Answer:** Every checkout request carries a stable `idempotency_key`. If a supplier returns an **ambiguous timeout** (unknown whether the reservation succeeded upstream), `src/routeiq/cache_failover.py` returns `AMBIGUOUS_CHECK` and halts retries so callers reconcile booking status before any second attempt—never blindly retrying onto a backup supplier.

### Q8. How does this scale from prototype to TBO production?
**Answer:** Through our **4-Phase Enterprise Rollout**: (1) Current Prototype + Read-Only TBO Sandbox Validation, (2) **Shadow Mode** logging real multi-supplier responses + Doubly Robust Off-Policy Evaluation (Dudík et al., ICML 2011) before touching live traffic, (3) **Destination Canary** rolling out Adaptive Top-K on 2–3 high-volume cities with automated circuit-breaker rollback, and (4) **Global Ramp** with Redis-backed distributed RPM token buckets, PostgreSQL + pgvector, and asynchronous supplier fan-out.
