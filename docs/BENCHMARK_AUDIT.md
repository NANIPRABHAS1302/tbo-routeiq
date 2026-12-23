# TBO RouteIQ — Critical Benchmark & Metric Audit

> **Scope & Label:** `SYNTHETIC_PROTOTYPE_BENCHMARK` (not TBO production metrics).  
> **Single Source of Truth:** `src/routeiq/metrics.py` → `data/outputs/metrics.json` (`n = 30` random seeds, `seeds 42..71`, `30` mixed-scenario searches per seed = `900` total searches per strategy, `16` simulated hotel suppliers, two-sided Student-t 95% CIs with `df = 29, t = 2.0452`).

This document provides an exact formula-level audit of every KPI displayed in the **Executive Hub** and **README**, including numerator, denominator, units, sample size, and honest interpretation of unfavorable or counterintuitive numbers.

---

## 1. Exact KPI Audit Table (`routeiq_full`, 30 Seeds)

| Displayed KPI | Measured Mean [95% CI] | Exact Code Formula (`src/routeiq/metrics.py`) | Numerator | Denominator | Units | Sample Size |
|---|---|---|---|---|---|---|
| **Supplier Calls Saved** | **68.75%** `[68.75, 68.75]` | `(1.0 - (avg_calls / num_suppliers)) * 100.0` where `avg_calls = total_calls / requests_per_seed` | Mean supplier calls avoided (`16 - 5 = 11`) | Total connected suppliers (`num_suppliers = 16`) | Percentage (`%`) | 30 seeds (900 searches) |
| **Search p95 Latency** | **833.6 ms** `[757.4, 909.8]` | `np.percentile(e2e_latencies, 95)` where each search latency = `max(step_latencies) + overhead_ms` (`14.0 ms` with embeddings) | 95th percentile end-to-end search latency per seed | Per-seed latency distribution (`30` searches/seed), averaged across 30 seeds | Milliseconds (`ms`) | 30 seeds (900 searches) |
| **Best-Offer Coverage** | **65.89%** `[60.88, 70.90]` | `best_offer_hits / requests_per_seed` where hit = `best.supplier_id == oracle_best_sup or best.score >= 0.92 * oracle_best_score` | Searches where top-5 selected suppliers achieved exact oracle winner or ≥92% of 16-supplier oracle EV | `requests_per_seed` (`30` per seed) | Ratio / `%` | 30 seeds (900 searches) |
| **Bandit Adaptation (Drift Delta)** | **-24.37%** `[-28.26, -20.48]` | `((second_avg - first_avg) / abs(first_avg)) * 100.0` on `supplier_drift` steps (`step >= 15` vs `step < 15`) | Post-drift mean EV minus pre-drift mean EV | `abs(pre-drift mean EV)` | Percentage change (`%`) | 30 seeds (6 `supplier_drift` steps/seed: 3 pre, 3 post) |
| **Conversion Rate** | **29.89%** `[26.73, 33.05]` | `(confirmed_bookings / requests_per_seed) * 100.0` (booking intent drawn from `P_book ~ U[0.18, 0.35]`) | Confirmed bookings (primary + 1-hop failover recoveries) | `requests_per_seed` (`30` per seed) | Percentage (`%`) | 30 seeds (900 searches) |
| **Supplier L2B (Calls/Book)** | **18.62 : 1** `[15.67, 21.57]` | `total_calls / max(1, confirmed_bookings)` | Total outbound **supplier API search calls** (`~150` per seed) | Confirmed bookings (`~9` per seed) | Supplier calls per booking | 30 seeds (4,500 supplier calls) |
| **Kept Margin %** | **27.23%** `[26.33, 28.14]` | `(kept_margin_sum / kept_sell_sum) * 100.0` where margin = `sell_price - net_cost - fees - cancel_loss` | Sum of realized net contribution across confirmed bookings | Sum of `sell_price` across confirmed bookings | Percentage (`%`) | 30 seeds (confirmed bookings) |
| **EV per 1,000 Searches** | **₹10,225.3** `[9,946.9, 10,503.7]` | `(total_expected_net_contrib / requests_per_seed) * 1000.0` | Sum of top-ranked offer conditional EV scores (`ranker.py`) × 1,000 | `requests_per_seed` (`30` per seed) | INR (`₹`) per 1,000 searches | 30 seeds (900 searches) |
| **One-Hop Failover Recovery** | **100.0%** `[100.0, 100.0]` | `(failover_recoveries / primary_checkout_failures) * 100.0` (defaults to `100.0` if 0 failures and failover enabled, `0.0` when disabled) | Primary checkout failures recovered via revalidated 1-hop backup booking | Primary checkout failures (excluding `AMBIGUOUS_CHECK`) | Percentage (`%`) | 30 seeds |
| **Dedup Precision / Recall & False Merges** | **100.0% / 100.0%**, **0** false merges | Precision = `TP / (TP + FP)`, Recall = `TP / (TP + FN)`, `false_merge_count = FP` on labelled offer pairs | `TP` (correctly merged compatible duplicate pairs) | `TP + FP` (precision) / `TP + FN` (recall) | Ratio / count | 30 seeds + **580-pair stress test** (`tests/test_phase1_engine.py`: 200 synonym dups, 200 adversarial near-misses, 180 hard-attr traps → **0 false merges**) |

---

## 2. Explicit Clarification: Look-to-Book Ratio (`18.62 : 1`)

In B2B hotel distribution (like TBO.com), **Look-to-Book (L2B)** can mean two distinct metrics depending on the denominator/numerator:

1. **Supplier-Side L2B (what RouteIQ measures and reports):**
   $$\text{Supplier L2B} = \frac{\text{Total Outbound Supplier API Search Calls}}{\text{Confirmed Bookings}}$$
   - For `routeiq_full` (5 suppliers called per search), 30 searches generate `150` outbound supplier calls and `~8.97` confirmed bookings per seed. Because `E[1/X] > 1/E[X]` across seeds (Jensen's inequality), the 30-seed mean is **`18.62 : 1`** (`95% CI [15.67, 21.57]`).
   - For `all_suppliers` (16 suppliers called per search), 30 searches generate `480` outbound supplier calls → **`55.11 : 1`** (`95% CI [48.56, 61.65]`).
   - Thus RouteIQ reduces supplier-facing L2B load by **~66.2%** (`55.1:1 → 18.6:1`).

2. **Customer-Side Searches per Booking (distinct metric):**
   $$\text{Customer Searches / Booking} = \frac{\text{Customer Searches}}{\text{Confirmed Bookings}} \approx \frac{1}{0.2989} \approx 3.35 : 1$$

The **Executive Hub** KPI label and hover tooltip have been explicitly updated to **`Supplier L2B (Calls/Book)`** so there is zero ambiguity between supplier API calls per booking and customer searches per booking.

---

## 3. Honest Audit of Bandit Adaptation (`-24.37%`)

We deliberately preserve and expose the exact `-24.37%` figure rather than smoothing, shifting, or hiding it. Here is why it is negative in the 30-seed benchmark:

1. **Formula & Sign Convention (`src/routeiq/metrics.py` lines 579–585):**
   $$\text{Bandit Adaptation} = \frac{\overline{\text{EV}}_{\text{post-drift}} - \overline{\text{EV}}_{\text{pre-drift}}}{\left|\overline{\text{EV}}_{\text{pre-drift}}\right|} \times 100\%$$
   A **negative value** means the mean expected net contribution in the second half of `supplier_drift` steps (`step >= 15`) was lower than in the first half (`step < 15`).

2. **Exogenous Drift Shock Affects Even the 16-Supplier Oracle:**
   In `simulator.py`, once `step >= total_steps // 2` under `supplier_drift`, the highest-margin tier-0 suppliers (`SUP_01`–`SUP_04`) suffer a `-0.25` reliability drop and `1.85x` latency multiplier, while lower-margin tier-2 suppliers (`SUP_13`–`SUP_16`) improve by `+0.18` reliability. Even calling **all 16 suppliers** (`all_suppliers` oracle) experiences an exogenous **`-16.28%`** (`95% CI [-20.14%, -12.42%]`) post-drift EV drop because the best margins were degraded.

3. **Comparison Against `no_bandit` and All Baselines:**

| Strategy / Ablation | Bandit Drift Delta [95% CI] |
|---|---|
| `all_suppliers` (16-supplier oracle) | `-16.28% [-20.14%, -12.42%]` |
| `random_k` (5 random suppliers) | `-21.35% [-25.98%, -16.72%]` |
| `no_bandit` / `static_top_k` (static top-5) | `-23.92% [-28.40%, -19.43%]` |
| **`routeiq_full` (LightGBM + ε-greedy + contract floors)** | **`-24.37% [-28.26%, -20.48%]`** |
| `price_only_ranker` (static top-5, lowest price) | `-37.71% [-45.49%, -29.94%]` |

4. **Root Cause of `routeiq_full` vs. `no_bandit` Parity on 30-Request Seeds:**
   - Each seed runs `30` searches cycling round-robin across `5` scenarios, giving only **`6` `supplier_drift` searches per seed (`3` pre-drift, `3` post-drift)**.
   - `SupplierRouter._fit_model_if_ready()` trains its LightGBM model after `60` supplier outcomes (`12` searches) and retrains every `40` outcomes (`8` searches). In a 30-search episode, only `1–2` retraining cycles occur after the midpoint shock — too short for the online bandit to statistically separate from `no_bandit` (`-24.37%` vs `-23.92%`, overlapping 95% CIs) while also paying the contractual exposure floor cost (`SUP_06` 12%, `SUP_11` 8%) and `ε = 0.12` exploration tax.
   - **Production Implication (Shadow Mode / Phase 2):** Online contextual bandits require longer stationary/post-drift horizons (hundreds of searches per destination cluster) or faster exponential recency weighting before outperforming static priors after sudden regime shifts.
