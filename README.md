# TBO RouteIQ — Round 2 Prototype

> **DISCLAIMER: ALL OUTPUTS, METRICS, AND BENCHMARKS IN THIS REPOSITORY ARE SYNTHETIC PROTOTYPE BENCHMARKS (NOT TBO PRODUCTION METRICS).**

**Hackathon:** VoyageHack 4.0 · TBO.com  
**Track:** Multi Supplier Optimization  
**Team:** Catch Me If You Can — P. Lakshmi Narasimha Reddy & Chegireddy Pravallika Reddy

## Architecture

- `src/routeiq/ranker.py`: Expected-profit ranking formula with optional soft price-premium penalty:
  ```text
  Score = P_book * ((1 - p_fail) * (sell_price - net_cost - fees - cancel_loss) - p_fail * failure_cost)
  ```
- `src/routeiq/router.py`: Baselines (`all_suppliers`, `random_k`, `static_top_k`) and `lgbm_epsilon_greedy` set-aware selection (default top-k = 5 out of 16 suppliers) with failure cooldowns and decision reason codes.
- `src/routeiq/dedup.py`: Hard attribute compatibility checks FIRST (`hotel_id`, `check_in`, `check_out`, `adults`, `children_ages`, `meal_plan`, `refundable`, `cancel_deadline_hrs`, `bed_type`, `view`, `smoking`, `accessible`, `currency`, `tax_inclusive`) before any similarity clustering. Uses a deterministic token/TF-IDF fallback when ONNX INT8 MiniLM is not cached locally, and tracks `false_merge_count` and `incompatible_merge_count` separately.
- `src/routeiq/cache_failover.py`: TTL-bounded backup store with offer fingerprints and policy snapshots. Never auto-confirms from cache; requires revalidation, surfaces `price_delta`, enforces `idempotency_key` deduplication, and returns `AMBIGUOUS_CHECK` on ambiguous timeouts.
- `src/routeiq/simulator.py` & `src/routeiq/metrics.py`: Seeded 16-supplier simulator with ground truth for skipped suppliers across all 5 scenarios (`normal_replay`, `peak_5x_timeouts`, `supplier_drift`, `room_traps`, `checkout_chaos_ambiguous`) plus ablations. Exports `data/outputs/metrics.json` and `data/outputs/summary.csv`.
- `src/routeiq/api.py`: FastAPI service (`/health`, `/simulate`, `/rank`, `/book`, `/metrics`).
- `dashboards/app.py`: Streamlit dashboard reading directly from `data/outputs/metrics.json`.

## Quickstart

```powershell
# Run tests
pytest -q

# Run seeded simulation and generate data/outputs/metrics.json + summary.csv
python -m routeiq.simulator

# Launch FastAPI
uvicorn routeiq.api:app --app-dir src --reload --port 8000

# Launch Streamlit dashboard
streamlit run dashboards/app.py
```
