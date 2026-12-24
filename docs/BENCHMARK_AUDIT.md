# TBO RouteIQ — Critical Benchmark & Safety Audit

> **Scope & Label:** `SYNTHETIC_PROTOTYPE_BENCHMARK` (not TBO production metrics).  
> **Active Single Source of Truth:** `src/routeiq/metrics.py` → `data/outputs/metrics.json` (`n = 30` random seeds, `seeds 42..71`, `200` mixed-scenario searches/seed = `6,000` searches per strategy + `25` empirical warm-up searches/seed, `16` simulated hotel suppliers, two-sided Student-t 95% CIs with `df = 29, t = 2.0452`).  
> **Preserved Before-Step-1 Archive:** `data/outputs/archive_before_step1/metrics_before.json` (`30 × 30` pre-upgrade baseline).

---

## 1. Exact KPI Audit Table (`routeiq_full` & `routeiq_decaying_eps`, 30 Seeds × 200 Searches)

| Displayed KPI | `routeiq_full` (ε=0.12) | `routeiq_decaying_eps` (0.20→0.03) | Exact Code Formula (`src/routeiq/metrics.py`) | Numerator / Denominator |
|---|---:|---:|---|---|
| **Supplier Calls Saved** | **68.75%** | **68.75%** | `(1.0 - (avg_attempted_calls / 16)) * 100.0` | Intentionally avoided calls / 16 (**RPM throttles excluded**) |
| **RPM Throttles (Separate)** | **0.0** | **0.0** | `rpm_throttles` (`all_suppliers`: **23.5 / seed**) | Calls rejected by token bucket (never counted as saved) |
| **Search p95 Latency** | **751.7 ms** `[712.8, 790.6]` | **748.1 ms** `[710.0, 786.3]` | `np.percentile(e2e_latencies, 95)` (`max(step_latencies) + 14 ms`) | 95th percentile end-to-end latency (`all_suppliers`: `1,523.5 ms`) |
| **Exact-Oracle Match %** | **65.8%** | **66.4%** | `exact_oracle_hits / requests_per_seed * 100` | Chosen winner == unthrottled 16-supplier oracle winner |
| **Cheapest-Offer Recall %** | **32.3%** | **33.3%** | `cheapest_offer_hits / requests_per_seed * 100` | Selected subset includes cheapest same-room & same-terms offer of all 16 |
| **Coverage (≥92% Base EV)** | **75.2%** | **76.2%** | `best_offer_hits / requests_per_seed * 100` | Selected winner achieves exact oracle or ≥92% of unthrottled oracle `base_score` |
| **Realised Profit / 1k Searches** | **₹11,546.5** `[10,983, 12,110]` | **₹11,655.4** `[11,074, 12,237]` | `(realised_profit_sum / requests_per_seed) * 1000` | Realised net margin on confirmed bookings **minus `failure_cost`** on unrecovered failures |
| **Realised Kept Margin %** | **27.89%** *(gross 27.95%)* | **28.00%** *(gross 28.04%)* | `(realised_profit_sum / kept_sell_sum) * 100` | Realised net profit (after `failure_cost`) / realised sell price |
| **Base EV / 1k Searches** | **₹10,602.7** | **₹10,650.6** | `(sum(best.base_score) / requests_per_seed) * 1000` | Pure conditional EV (`premium_penalty` kept in `rank_score` ONLY) |
| **Supplier L2B (Calls/Book)** | **17.48 : 1** | **17.41 : 1** | `dispatched_calls / max(1, confirmed_bookings)` | Outbound supplier API calls / confirmed bookings (`all_suppliers`: `53.35:1`) |
| **Conversion Rate %** | **29.18%** | **29.32%** | `(confirmed_bookings / requests_per_seed) * 100` | Confirmed bookings (primary + 1-hop failover) / total searches |
| **1-Hop Failover Recovery** | **93.0%** | **97.7%** | `(failover_recoveries / primary_checkout_failures) * 100` | Recovered failures / primary failures (strict 1-hop; `no_failover`: `0.0%`) |
| **Dedup Precision / Recall** | **100% / 100%**, **0** false merges | **100% / 100%**, **0** false merges | Pairwise TP/(TP+FP), TP/(TP+FN) | 30-seed benchmark + **0/580** Phase 1 pairs + **0/58** independent Step 2 holdout |

---

## 2. Explicit Clarification: Supplier L2B vs. Customer L2B

- **Supplier-Side L2B (`17.48 : 1` for `routeiq_full`, `17.41 : 1` for `routeiq_decaying_eps`):**
  `dispatched_supplier_calls / confirmed_bookings`. Versus `all_suppliers` (`53.35 : 1`), RouteIQ cuts outbound supplier call load per booking by **67.4%**.
- **Customer-Side Searches per Booking (`~3.4 : 1`):**
  `1 / conversion_rate ≈ 1 / 0.2932 ≈ 3.41` customer searches per confirmed booking.
- The Executive Hub labels this metric explicitly as **`Supplier L2B (Calls/Book)`**.

---

## 3. Absolute Pre-Drift vs. Post-Drift Audit (`supplier_drift` Scenario)

In `supplier_drift`, at `step >= 100` (`N//2`), tier-0 suppliers (`SUP_01`–`SUP_04`) suffer an exogenous `-0.25` reliability drop and `1.85x` latency multiplier, lowering even the unthrottled 16-supplier oracle by **`-16.21%`**.

| Strategy / Ablation | Pre-Drift Realised Profit / 1k | Post-Drift Realised Profit / 1k | Base EV Drift Delta |
|---|---:|---:|---:|
| `oracle_unthrottled_16` | ₹12,953.8 | ₹10,449.0 | -16.21% |
| `all_suppliers` (throttled) | ₹12,953.8 | ₹10,420.9 | -16.23% |
| `static_top_k` / `no_bandit` (warm-up) | ₹12,712.8 | ₹10,606.2 | -21.96% |
| **`routeiq_full` (fixed ε=0.12)** | **₹11,970.4** | **₹10,039.3** | **-19.60%** |
| **`routeiq_decaying_eps` (0.20→0.03)** | **₹12,301.1** | **₹9,962.7** | **-19.02%** |
| `no_failover` | ₹10,428.5 | ₹8,666.2 | -19.60% |
| `no_ev_ranker` | ₹8,146.8 | ₹7,614.4 | -23.48% |

**Honest Interpretation:**
1. **Bandit adaptation improves post-drift EV retention by +2.36 pp (`routeiq_full`) to +2.94 pp (`routeiq_decaying_eps`) over `no_bandit` (`-21.96%`)** at 200 searches/seed (and **+4.08 pp** at 1,000 searches/seed in our pre-Step-1 audit sweep).
2. **Warm-up `static_top_k` still leads in overall realised profit (`₹12,137.7` vs `₹11,655.4`)** because 25 warm-up searches already identify tier-0 suppliers well while `routeiq` pays contractual exposure floors (`SUP_06` 12%, `SUP_11` 8%) and exploration overhead.
3. **Realised profit subtracting `failure_cost` fixes the earlier `no_failover` reporting blind spot:** `no_failover` now honestly drops by **-₹1,473.5 / 1k** (`₹11,546.5 → ₹10,073.0`) and **-1.44 pp** realised margin (`27.89% → 26.45%`).

---

## 4. Step 2 Safety Holdout Audit (`tests/test_step2_safety.py`)

Independent **58-pair holdout** (separate from the original 580 pairs in `tests/test_phase1_engine.py`):
- **48 negative traps** (14 negation traps, 14 view/room-tier conflicts, 14 unknown/missing commercial status traps, 6 `payment_terms`/child-age/cancel-deadline edge cases) → **48/48 rejected (`FP = 0`, 0 false merges)**.
- **10 unseen true duplicate paraphrases** → **10/10 merged (`TP = 10`, `FN = 0`)**.
- **Result:** `Precision = 100.0%`, `Recall = 100.0%`, `False Merges = 0`.
- **Backup Failover Hardening:** Verified strict 1-hop failure stop (`FAILED`, `failover_hops=1`, never silently tries backup #2), backup ambiguous timeout (`AMBIGUOUS_CHECK`, zero silent re-booking), and upward/downward backup reprice consent (`PRICE_CHANGED_CONFIRM_REQUIRED`).

---

## 5. Technical Grounding & References

> **Strict Provenance Notice:** Every call-saving, p95 latency, coverage, and realised profit figure audited in this document is measured **exclusively from our own reproducible synthetic benchmark (`30 seeds × 200 searches`, `data/outputs/metrics.json`)** — never borrowed from external papers or vendor case studies.

- **Subset Bandits & Contextual Routing:** Chen, Wang, & Yuan (ICML 2013) — Combinatorial Multi-Armed Bandits (super-arm subset selection); Li et al. (WWW 2010) — Contextual Bandits.
- **Fan-Out Tail Latency:** Dean & Barroso (CACM 2013) — *The Tail at Scale*.
- **Scoring & Embedding Models:** Ke et al. (NeurIPS 2017) — LightGBM; Wang et al. (NeurIPS 2020) — MiniLM.
- **Entity Matching & Negation Limits:** Li et al. (PVLDB 2021, Ditto) & García-Ferrero et al. (EMNLP 2023) — grounding our hard 14-field + `payment_terms` + negation/unknown-status safety gate before semantic similarity.
- **Shadow-Mode Off-Policy Evaluation (Phase 2):** Dudík, Langford, & Li (ICML 2011) — Doubly Robust Off-Policy Evaluation.
- **Industry Reliability References:** Travelgate Traffic Optimizer, AWS Builders' Library (timeouts/retries), Azure Circuit Breaker pattern, and Stripe Idempotent Requests.
