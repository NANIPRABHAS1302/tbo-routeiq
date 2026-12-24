# TBO RouteIQ — Final Benchmark & Evaluation Results

**Strict Provenance Notice:** RouteIQ strictly separates its four evaluation/validation sources. **No synthetic benchmark result is presented as TBO production performance, and no single-feed TBO Sandbox call is used to fabricate 16-supplier routing savings.**

---

## Experiment A — Frozen 30-Seed Multi-Supplier Benchmark (`data/outputs/metrics.json`)

- **Data Label:** `SYNTHETIC_PROTOTYPE_BENCHMARK (not TBO production metrics)`
- **Protocol:** `30` independent random seeds × `200` searches/seed (`25` warm-up searches/seed for learned priors), `16` simulated suppliers, Student-$t$ `95%` confidence intervals ($df=29$).

### 1. Seven-Strategy Comparison

| Strategy | Calls Saved % | RPM Throttles | Search p95 (ms) | Realised Profit / 1k (₹) | EV / 1k (₹) | Realised Margin % | Supplier L2B | 1-Hop Failover % | Exact Oracle % | Cheapest Recall % | Drift Score % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `oracle_unthrottled_16` | 0.00% | 0.0 | 1,538.9 | 12,288.0 | 11,284.3 | 28.53% | 53.73:1 | 94.30% | 100.00% | 100.00% | -16.21% |
| `all_suppliers` (throttled 16) | 0.00% | **23.5** | 1,523.5 | 12,285.2 | 11,283.9 | 28.54% | 53.35:1 | 94.30% | 99.95% | 99.42% | -16.23% |
| `static_top_k` (warm-up K=5) | 68.75% | 0.0 | 778.9 | 12,137.7 | 11,083.5 | 28.66% | 17.04:1 | 95.07% | 85.23% | 31.70% | -21.96% |
| `random_k` (K=5) | 68.75% | 0.0 | 1,027.3 | 10,472.6 | 9,268.0 | 25.96% | 17.86:1 | 95.97% | 31.88% | 32.30% | -17.58% |
| `price_only_ranker` (K=5) | 68.75% | 0.0 | 778.9 | 8,933.0 | 7,522.8 | 25.58% | 19.36:1 | 97.83% | 11.30% | 35.18% | -28.34% |
| `routeiq_full` (fixed $\varepsilon=0.12$) | 68.75% | 0.0 | 751.7 | 11,546.5 | 10,602.7 | 27.89% | 17.48:1 | 93.05% | 65.82% | 32.33% | -19.60% |
| **`routeiq_decaying_eps` (0.20→0.03)** | **68.75%** | **0.0** | **748.1** | **11,655.4** | **10,650.6** | **28.00%** | **17.41:1** | **97.74%** | **66.42%** | **33.28%** | **-19.02%** |

**95% Student-$t$ Confidence Intervals (`routeiq_decaying_eps`, $n=30$):**
- Search p95 Latency: **`748.1 ms` `[710.0, 786.3]`** (50.9% lower tail latency than `all_suppliers` at `1,523.5 ms`).
- Realised Profit / 1k Searches: **`₹11,655.4` `[₹11,073.6, ₹12,237.2]`** (+₹2,722.4 / 1k vs. `price_only_ranker`, +₹1,182.8 / 1k vs. `random_k`).
- Expected Net Contribution / 1k Searches: **`₹10,650.6` `[₹10,397.8, ₹10,903.3]`**.
- 1-Hop Failover Recovery Rate: **`97.74%` `[95.50%, 99.99%]`**.

### 2. Four-Component Ablation Study (Relative to `routeiq_full`)

| Ablation Variant | Realised Profit / 1k (₹) | EV / 1k (₹) | Kept Margin % | 1-Hop Failover % | Dup Recall % | Search p95 (ms) | Drift Score % | Key Takeaway |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `routeiq_full` (reference) | 11,546.5 | 10,602.7 | 27.89% | 93.05% | 100.0% | 751.7 | -19.60% | Full pipeline baseline |
| `no_ev_ranker` | **8,158.7** | **6,690.4** | **23.60%** | 96.65% | 100.0% | 751.7 | -23.48% | Removing EV ranker destroys **-₹3,387.8/1k** profit & **-4.29 pp** margin |
| `no_failover` | **10,073.0** | 10,602.7 | **26.45%** | **0.00%** | 100.0% | 751.7 | -19.60% | Removing 1-hop failover destroys **-₹1,473.5/1k** realised profit |
| `no_embeddings` | 11,546.5 | 10,602.7 | 27.89% | 93.05% | **51.9%** | 741.7 | -19.60% | Removing semantic similarity drops duplicate recall **100% -> 51.9%** |
| `no_bandit` | 12,137.7 | 11,083.5 | 28.66% | 95.07% | 100.0% | 778.9 | **-21.96%** | Static priors beat fixed $\varepsilon=0.12$ in short stationary runs, but suffer worse drift (**-21.96%** vs **-19.02%**) & slower p95 (**778.9 ms** vs **748.1 ms**) |

### 3. Honest Trade-Off Note on `static_top_k` vs. `routeiq_decaying_eps`
In short 200-search stationary windows, `static_top_k` with warm-up priors achieves higher raw profit (`₹12,137.7` vs. `₹11,655.4`) because it pays zero exploration tax and skips contractual exposure floors (`SUP_06`/`SUP_11`). `routeiq_decaying_eps` improves p95 latency (`748.1 ms` vs `778.9 ms`), improves drift resilience (`-19.02%` vs `-21.96%`), enforces contractual exposure compliance, and recovers `97.74%` of eligible checkout failures.

---

## Experiment B — Independent Phase 3.6 Price Competitiveness (`data/outputs/phase_3_6/evaluation.json`)

- **Protocol:** `10 seeds × 150 identical searches` (`1,500` comparable searches); isolates why fixed $K=5$ hits ~30–33% cheapest-offer recall (5/16 = 31.25% random inclusion baseline under idiosyncratic price shocks) and evaluates an **experimental** Adaptive Top-K (`K=5->8`).

| Strategy | Experimental? | Calls / Search | Calls Saved % | p95 Latency (ms) | Cheapest-Equiv Recall % | Mean Price Regret % | p90 Price Regret % | EV Coverage % | EV / 1k (₹) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `all_suppliers` | No | 16.00 | 0.00% | 1,517.0 | 100.00% | 0.000% | 0.000% | 100.00% | 11,252.7 |
| `static_top_k` | No | 5.00 | 68.75% | 701.2 | 33.09% | 3.121% | 8.238% | 58.07% | 9,977.8 |
| `random_k` | No | 5.00 | 68.75% | 1,045.0 | 31.60% | 3.206% | 8.447% | 41.07% | 9,013.4 |
| `routeiq_full` | No | 5.00 | 68.75% | 747.2 | 31.73% | 3.284% | 8.584% | 71.40% | 10,415.2 |
| `routeiq_decaying_eps` | No | 5.00 | 68.75% | 765.0 | 30.33% | 3.347% | 8.276% | 74.67% | 10,540.6 |
| **`experimental_adaptive_top_k`** | **Yes (Research)** | **7.18** | **55.14%** | **882.1** | **44.67%** | **2.324%** | **6.889%** | **85.20%** | **10,861.4** |

---

## Experiment C — Matching, Enrichment & Independent Listing Ranking (`data/outputs/phase_3_6/evaluation.json`)

| Evaluation Module | Fixture / Sample | Precision | Recall | F1 / Primary Metric | Key Safety Result |
|---|---|---:|---:|---:|---|
| **Room Deduplication (Phase 1 + Step 2 Holdout)** | `580` + `58` pairs | **1.0000** | **1.0000** | **0 False Merges** | 0 incompatible merges across negations, view tiers, `payment_terms`, and unknown statuses |
| **Hotel Property Entity Resolution** | `13` adversarial pairs | **1.0000** | **1.0000** | **F1 = 1.0000** (92.31% 3-class exact) | Zero cross-country or multi-branch false merges; conflicting GIATA IDs flagged `REVIEW_REQUIRED` |
| **Sightseeing Commercial Matching** | `13` adversarial pairs | **1.0000** | **1.0000** | **F1 = 1.0000** | Transfer/meal/duration/access mismatches strictly blocked |
| **Content Enrichment** | Multi-supplier merge | — | — | **70.84% -> 95.84%** (**+25.00 pp**) | Provenance tracked per field |
| **Image Enrichment** | `5` Pillow fixtures | — | — | **100% detection accuracy** | Exact SHA-256 separated from perceptual dHash + low-res flagging |
| **Customer Listing Ranking (Independent Ground Truth)** | `40 queries × 15 items` | — | — | **NDCG@10 = 0.9061**, **P@5 = 0.9450** | Beats Price-Only (**0.8245 / 0.9050**) and Random (**0.6935 / 0.7550**) |

---

## Experiment D — Official TBO Hotel API v2.1 Read-Only Sandbox Observations

- **Endpoint:** `api.tbotechnology.in/TBOHolidays_HotelAPI` (Authorized Sandbox, Read-Only)
- `POST /CityList` (`CountryCode=IN`): `HTTP 200` (`Code 200`), **`1,137`** Indian cities (`Bengaluru = 111124`), `1,567.3 ms`
- `POST /TBOHotelCodeList` (`111124`): `HTTP 200` (`Code 200`), **`4,674`** Bengaluru hotel codes, `2,452.6 ms`
- `POST /Hoteldetails` (`3` codes): `HTTP 200` (`Code 200`), **`3`** rich profiles, `685.1 ms`
- `POST /Search` (`40` codes, 2A, 2N): `HTTP 200` (`Code 200`), **`17` hotels / `76` room offers** (`Currency: USD`), `2,988.9 ms`
- End-to-End `IntegrationService` (`35` codes + `/Hoteldetails`): **`15` normalized hotels / `69` room offers** (`USD`), `2,762.2 ms`; field coverage: **`100.0%`** availability, **`100.0%`** cancellation rules, **`0.0%`** payment terms (preserved honestly as `Unknown`), **`33.3%`** image/amenity enrichment.
- Transactional `Book`, `Cancel`, and `PreBook` remain **disabled**.
