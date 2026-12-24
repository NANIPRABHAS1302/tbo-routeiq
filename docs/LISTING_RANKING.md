# Two-Stage Customer-Facing Listing Ranking

## 1. Separation of Ranking Concerns

TBO RouteIQ cleanly separates two distinct ranking responsibilities:

1. **Stage 1 — Supplier Offer Selection (`src/routeiq/ranker.py`, preserved untouched):** Evaluates candidate supplier offers for a single room/product using Conditional Expected Net Contribution under margin-floor and price-cap guardrails.
2. **Stage 2 — Customer-Facing Product Listing Ranker (`src/routeiq/listing_ranker.py`):** Orders consolidated hotels and sightseeing experiences on customer search pages using transparent, customer-safe features without leaking private supplier acquisition costs or margins.

---

## 2. Stage 1 Eligibility Gate & Stage 2 Formula

- **Hard Eligibility Gate:** Any candidate with `available == False`, `meets_mandatory_filters == False`, exceeding `max_budget_minor`, or failing `require_refundable` is excluded before scoring. **Unavailable inventory is never recommended.**
- **Configurable Experimental Weights (Stage 2):**

| Feature | Normalized Domain | Initial Experimental Weight |
| :--- | :---: | :---: |
| `search_relevance` | $[0, 1]$ | `0.30` |
| `price_competitiveness` | $1 - \frac{p - p_{\min}}{p_{\max} - p_{\min}} \in [0, 1]$ | `0.25` |
| `supplier_reliability` | $[0, 1]$ | `0.20` |
| `content_completeness` | $[0, 1]$ | `0.15` |
| `verified_guest_rating` | $\text{rating} / 5.0 \in [0, 1]$ (optional) | `0.10` |

> **Weight Policy:** These weights are explicitly labeled as **configurable experimental priors**, not proven production optima. When optional data such as `verified_guest_rating` is missing (`None`), weights automatically renormalize across the remaining active features so new/unrated properties are never unfairly penalized as `0.0`.

- **Supported Customer Sort Modes:** `recommended`, `price_asc`, `price_desc`, `rating`, `cancellation_flexibility`.
- **Transparent `"Why recommended?"` Explanations:** Derived directly from actual normalized feature scores and refundability terms (zero private supplier margin leakage).

---

## 3. Independent Evaluation (`data/outputs/phase_3_6/evaluation.json`)

Evaluated across **`40` queries × `15` candidates** (`20%` intentionally unrated to verify renormalization) against **independent latent traveler utility grades (`0..3`)** generated from hidden property quality, fair-price threshold, cancellation preference, and Gaussian noise—**never** generated from `listing_ranker.py`'s weighted formula:

| Ranking Strategy | NDCG@10 | Precision@5 |
| :--- | :---: | :---: |
| **RouteIQ Stage 2 Listing Ranker** | **`0.9061`** | **`0.9450`** |
| `price_only_baseline` (`price_asc`) | `0.8245` | `0.9050` |
| `random_baseline` | `0.6935` | `0.7550` |

> **Synthetic Disclosure:** These offline ranking metrics measure alignment with simulated independent traveler preference labels—not real-world conversion lift.
