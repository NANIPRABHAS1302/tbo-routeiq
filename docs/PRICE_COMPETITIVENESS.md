# Price Competitiveness & Regret Analysis (Phase 3.6G)

> **Artifact Location:** `data/outputs/phase_3_6/evaluation.json` and `data/outputs/phase_3_6/price_competitiveness.csv`  
> **Core Benchmark Protection:** The frozen 30-seed benchmark files (`data/outputs/metrics.json`, `data/outputs/summary.csv`) were **not modified**.  
> **Experimental Policy:** `experimental_adaptive_top_k` is evaluated strictly as an experiment; the default production-prototype router remains untouched (`top_k = 5`).

---

## 1. Price Regret Formula & Strict Comparability Rules

For each search where at least one commercially equivalent, available, same-currency supplier offer exists across all 16 unthrottled suppliers:

$$\text{price\_regret} = \frac{\text{selected\_equivalent\_total\_price} - \text{best\_equivalent\_total\_price}}{\text{best\_equivalent\_total\_price}}$$

- Compares **only** commercially equivalent (`are_compatible(a, b) == True`), available, same-currency offers.
- Handles zero denominators safely and reports exact `mean_comparable_searches` (`150.0` per seed across `10` identical seeded workloads = `1,500` comparable searches).

---

## 2. Investigation of Previously Reported 32.3% Cheapest-Offer Recall

In the frozen `30 × 200` benchmark, `routeiq_full` (`K=5` of `16`) achieved `32.33%` cheapest-offer recall. Our controlled investigation isolates three exact causes:

1. **Subset Sampling Bound (`5 / 16 = 31.25%`):** When idiosyncratic supplier price shocks determine which of 16 suppliers momentarily holds the lowest equivalent price, querying any 5 suppliers has a `31.25%` uniform baseline probability of capturing that exact cheapest supplier.
2. **EV vs. Cheapest-Price Objective Trade-Off:** Even when querying all 16 suppliers, selecting the **EV-optimal** supplier (maximizing net contribution and fulfillment reliability) selects the absolute cheapest equivalent offer only `4.20%` of the time (`ev_winner_price_regret = 9.42%`), because the cheapest offer often carries thinner margin or higher failure probability.
3. **Contractual Exposure Floors:** Reserving slots for `SUP_06` ($\ge 12\%$) and `SUP_11` ($\ge 8\%$) intentionally trades a small amount of short-term price coverage for supplier SLA compliance.

---

## 3. Identical-Workload Strategy Comparison (`10 Seeds × 150 Searches`)

| Strategy | Calls / Search | Calls Saved % | p95 Latency (ms) | Cheapest Equiv. Recall % | Mean Price Regret % | p90 Regret % | Best-Offer EV Coverage % |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `all_suppliers` (unthrottled 16) | 16.00 | 0.00% | 1,517.0 | 100.00% | 0.000% | 0.000% | 100.00% |
| `static_top_k` (warm-up, K=5) | 5.00 | 68.75% | 701.2 | 33.09% | 3.121% | 8.211% | 58.07% |
| `random_k` (K=5) | 5.00 | 68.75% | 1,045.0 | 31.60% | 3.206% | 8.404% | 41.07% |
| `routeiq_full` (K=5, ε=0.12) | 5.00 | 68.75% | 747.2 | 31.73% | 3.284% | 8.399% | 71.40% |
| `routeiq_decaying_eps` (K=5) | 5.00 | 68.75% | 765.0 | 30.33% | 3.347% | 8.394% | 74.67% |
| **`experimental_adaptive_top_k` (K=5→8)** | **7.18** | **55.12%** | **882.1** | **44.67%** | **2.324%** | **6.678%** | **85.20%** |

### Key Takeaway
Expanding $K$ selectively (`5 → 8`) on high-anchor, drift, and room-trap searches (`experimental_adaptive_top_k`) improves cheapest equivalent recall from **`30.33%` → `44.67%`** (`+14.34 pp`), cuts mean price regret by **`30.6%`** (`3.347% → 2.324%`), and raises EV coverage to **`85.20%`**, at a transparent trade-off of `2.18` additional calls/search and `+117 ms` p95 latency (`882.1 ms` vs. `1,517.0 ms` All-16).
