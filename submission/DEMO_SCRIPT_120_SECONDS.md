# TBO RouteIQ — 120-Second Judge Demo Script

**Format:** Live Local Demo (`http://127.0.0.1:8000/`) | **Target Runtime:** 2:00 minutes  
**Pre-Demo Check:** Confirm FastAPI server is running (`uvicorn routeiq.api:app --port 8000`) and local demo accounts are seeded via `scripts/seed_demo_accounts.py`.

---

### [0:00 – 0:20] Hook & Unified Multi-Supplier Search (Homepage + Agent Portal)
- **Screen:** Homepage (`Discover Hotels & Experiences`) -> Sign in as **Travel Agent**.
- **Say:** *"Travel aggregators query 16+ suppliers per search—causing high Look-to-Book pressure, slow tail latency, duplicate rooms with mismatched cancellation or meal terms, and failed checkouts. TBO RouteIQ solves this end-to-end across Hotels and Sightseeing."*
- **Action:** Show the 3 search tabs (**Hotels**, **Sightseeing & Experiences**, **Route Planner**), pick **Bengaluru** with the dual-month Date-Range Calendar & Multi-Room/Child-Age selector, and expand the **Supplier Routing Trace**.
- **Point Out:** LightGBM + decaying $\varepsilon$-greedy router selects **5 of 16** eligible suppliers (`68.75%` calls saved) while respecting RPM buckets, circuit breakers, and contractual exposure floors.

### [0:20 – 0:45] Official TBO Hotel API v2.1 Read-Only Live Sandbox
- **Action:** Switch Inventory Source dropdown from `SIMULATED SUPPLIER INVENTORY` to **`TBO SANDBOX INVENTORY`** (`TBO_API`) and click **Search**.
- **Say:** *"Now we switch to live read-only TBO Hotel API v2.1 Sandbox data. Notice zero silent fallback to simulated hotels: real Bengaluru sandbox properties render with their `TBO SANDBOX INVENTORY` badge, native `USD` currency preserved, live cancellation policies, missing payment terms honestly marked `Payment: Unknown`, and booking strictly disabled in read-only mode."*

### [0:45 – 1:10] Sightseeing Matching, Dynamic Pricing & 1-Hop Failover
- **Action:** Switch back to `SYNTHETIC`, click **Sightseeing & Experiences** -> **Compare Offers** (`Sightseeing`) for 5 seconds to highlight hard transfer/meal/access compatibility guards. Then return to **Hotels**, open **Select Room**, choose **`Primary Unavailable -> 1-Hop Backup Success`**, and click **Revalidate & Book**.
- **Say:** *"Every room and experience passes hard commercial compatibility gates before semantic matching—achieving zero false merges across 638 synthetic hotel pairs. At checkout, RouteIQ never confirms stale cache: when the primary supplier fails, it revalidates a backup offer in 1 hop, enforces explicit price-change consent and idempotency keys, and issues a unique `correlation_id`."*
- **Copy/Note** the generated `correlation_id`.

### [1:10 – 1:35] Operations Console — Provider Health, Match Inspectors & Audit Trace
- **Action:** Sign in as **Administrator**.
- **Point Out:**
  1. **External Provider Integration Panel:** Live `TBO_HOTEL_API` status (`CONNECTED`, read-only, zero exposed credentials).
  2. **Matching & Enrichment Inspectors:** Click **Property Matching** (`F1 = 1.00`), **Room Matching** (`0/638` false merges), and **Content Enrichment** (`+25 pp` completeness).
  3. **Audit Timeline:** Paste the `correlation_id` into **Trace** to show the exact primary failure -> backup revalidation -> confirmed sequence.

### [1:35 – 2:00] Executive Analytics — Honest Separation of Synthetic Benchmarks & Live Sandbox
- **Action:** Sign in as **Executive** (`Business Analytics`).
- **Say:** *"Finally, our Executive Hub strictly separates our frozen 30-seed synthetic benchmark from official sandbox observations. On 30 seeds, decaying-$\varepsilon$ RouteIQ cuts supplier calls by **68.75%**, reduces Search p95 latency from **1,523 ms to 748 ms**, achieves **97.74% 1-hop failover recovery**, and outperforms Price-Only ranking by **₹2,722 per 1,000 searches**. We also openly report our fixed-K cheapest-offer recall trade-off and show how Experimental Adaptive Top-K raises recall from 30.3% to 44.7% while still saving 55% of calls. Thank you—happy to take questions."*
