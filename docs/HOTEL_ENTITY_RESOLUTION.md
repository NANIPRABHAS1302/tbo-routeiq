# Hotel Entity Resolution & Commercial Room Compatibility

## 1. Two-Level Consolidation Architecture

TBO RouteIQ enforces a strict architectural boundary between **Level 1: Canonical Property Identity Matching** (`src/routeiq/property_matcher.py`) and **Level 2: Commercial Room-Type Matching** (`src/routeiq/dedup.py`).

| Layer | Module | Purpose | Outcomes |
| :--- | :--- | :--- | :--- |
| **Level 1 — Property Identity** | `src/routeiq/property_matcher.py` | Map duplicate supplier hotel listings to a non-destructive `CAN_HTL_*` canonical ID while preserving all original supplier records | `MATCHED`, `REVIEW_REQUIRED`, `DISTINCT` |
| **Level 2 — Room Equivalence** | `src/routeiq/dedup.py` | Cluster equivalent room offers within the same property ONLY after enforcing commercial policy equivalence & negation/view-tier guards | `EQUIVALENT` (safe merge) vs. `SEPARATE` |

---

## 2. Canonical Property Matching Pipeline (`property_matcher.py`)

1. **Normalization (Without Stripping Distinguishing Terms):**
   - Normalizes spelling variants (`Bangalore ↔ Bengaluru`, `Bombay ↔ Mumbai`, `Hotel ↔ Hotels`, `Resort ↔ Resorts`, `Road ↔ Rd`, `IN/India`, `AE/UAE`, `SG/Singapore`).
   - Explicitly preserves distinguishing branch and locality tokens (`airport`, `resort`, `beach`, `marina`, `whitefield`, `indiranagar`, `koramangala`, `banjara`, `calangute`, `colva`, `deira`, `orchard`, etc.).
2. **Candidate Blocking:** Blocks records by normalized `(country, city)` prior to pairwise scoring.
3. **Multi-Signal Scoring:** Combines RapidFuzz (`token_sort_ratio` + `ratio`, with `difflib` fallback), address token Jaccard, corpus TF-IDF cosine, Haversine distance, postal agreement, and trusted external IDs (`giata_id`, `tbo_id`, `expedia_id`).
4. **Hard Safety Guardrails:**
   - Conflicting countries → `DISTINCT` (never auto-merged).
   - Geographic distance `> 5.0 km` → `DISTINCT`.
   - Conflicting trusted external IDs → `REVIEW_REQUIRED` (queued for Admin review).
   - Distinct branch/locality tokens on same hotel chain (e.g., *Regency Bengaluru Airport* vs. *Regency Bengaluru Whitefield*) → `DISTINCT`.
   - Missing coordinates (`None`) are **never** treated as `0.0 km` distance; uncertain missing-coordinate pairs default to `REVIEW_REQUIRED`.
5. **Non-Destructive Mapping Persistence:** Admin review actions write to `canonical_property_mappings` without deleting or overwriting raw supplier rows.

### Evaluation Results (`data/outputs/phase_3_6/evaluation.json`)
- **Sample Size:** `13` labelled synthetic pairs (6 positive matches, 5 negative controls, 2 review-required traps).
- **Precision:** `1.0000` (`0` false positive merges) · **Recall:** `1.0000` · **F1:** `1.0000`
- **Overall Exact 3-Class Accuracy:** `92.31%` (`12/13` exact across `MATCHED` / `REVIEW_REQUIRED` / `DISTINCT`).

---

## 3. Extended Commercial Room Compatibility Gate (`dedup.py`)

Before any semantic or TF-IDF similarity is evaluated, `are_compatible(a, b)` enforces:
- **14 Core Mandatory Fields:** `hotel_id`, `check_in`, `check_out`, `adults`, `children_ages`, `meal_plan`, `refundable`, `cancel_deadline_hrs`, `bed_type`, `view`, `smoking`, `accessible`, `currency`, `tax_inclusive`.
- **6 Extended Commercial Policy Fields (when specified in `policy_snapshot`):** `payment_terms`, `payment_timing`, `deposit_conditions`, `mandatory_inclusions`, `ac_type`, `max_occupancy`.
- **Unknown-Value Rejection:** `None`, `""`, `"unknown"`, `"n/a"`, `"tbd"` never merge with known **or** unknown values.
- **Negation & View-Tier Guards:** Blocks `"balcony"` vs `"no balcony"`, `"non-refundable"` vs `"refundable"`, `"full ocean view"` vs `"partial ocean view"`.
- **Inspectable Explanations:** `explain_room_match(a, b)` powers both the Admin **Room Matching Inspector** and **Same-Product Comparison** view.
- **Verified Safety:** `0/580` Phase 1 pairs + `0/58` Step 2 holdout false merges (`100%` precision, `100%` recall).
