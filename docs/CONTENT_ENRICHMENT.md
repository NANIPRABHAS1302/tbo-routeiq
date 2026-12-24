# Property Content & Image Enrichment

## 1. Property Content Enrichment Engine (`src/routeiq/content_enrichment.py`)

Consolidates compatible supplier property records across **12 applicable fields** (`description`, `address`, `coordinates`, `checkin_policy`, `checkout_policy`, `wifi`, `dining`, `pool`, `spa`, `parking`, `accessibility`, `images`) while strictly preserving per-field provenance:

| Status | Meaning |
| :--- | :--- |
| `VERIFIED` | Populated and corroborated across $\ge 2$ compatible suppliers (or high-quality verified description) |
| `KNOWN` | Populated by a single supplier without contradiction |
| `UNKNOWN` | Missing across all suppliers — **never converted to `False`** |
| `CONFLICTING` | Suppliers explicitly disagree (e.g., `pool: True` vs. `pool: False`) — surfaced for Admin resolution instead of silently guessing |

### Description Quality Selection (Never Blindly Longest)
Each candidate description is scored on:
1. Supplier reliability (`0.40`)
2. Lexical diversity / non-duplication (`0.30`, penalizing repetitive spam or boilerplate like `"BEST DEAL!!! click here"`)
3. Concise factual balance (`0.30`, favoring informative 15–85 word summaries)
4. Factual consistency penalties if text claims an amenity contradicted by verified property facts.

### Exact Completeness Formula
$$\text{Completeness} = \frac{\text{verified or known populated applicable fields}}{\text{total applicable fields } (12)}$$

### Measured Synthetic Improvement (`data/outputs/phase_3_6/evaluation.json`)
- **Avg Completeness Before Enrichment:** **`70.84%`** (`8.5 / 12` fields per raw supplier)
- **Avg Completeness After Consolidation:** **`95.84%`** (`11.5 / 12` fields)
- **Measured Improvement Delta:** **`+25.00 pp`** (with missing attributes transparently preserved as `UNKNOWN` and genuine conflicts flagged `CONFLICTING`).

---

## 2. Image Enrichment Pipeline (`src/routeiq/image_enrichment.py`)

Built on **Pillow** over permitted local / representative synthetic assets (zero unlicensed scraping):

- **Validation & Quality Checks:** Validates decode integrity, dimensions (`min 320×200`), and aspect ratio (`0.5–2.8`), flagging low-resolution or missing offline assets transparently.
- **Strict Separation of Exact vs. Perceptual Duplicates:**
  - **Exact Duplicates:** Cryptographic **SHA-256** byte digest.
  - **Perceptual Near-Duplicates:** 64-bit grayscale **dHash** (difference hash) Hamming distance ($\le 8$).
- **Non-Destructive Guarantee:** Original supplier assets are never deleted; representative hero selection chooses the highest-resolution valid non-low-quality asset.
- **Category Galleries:** Supports `exterior`, `rooms`, `dining`, `amenities`, and `sightseeing`, returning **only categories with available valid imagery**.
- **Identity Policy:** Visual similarity is **never** used as standalone proof of property identity.

### Measured Fixture Verification (`data/outputs/phase_3_6/evaluation.json`)
- **Sample Assets:** `5` generated Pillow PNG fixtures (`1` base, `1` exact byte copy, `1` resized perceptual near-duplicate, `1` distinct room image, `1` low-resolution `120×80` image).
- **Results:** `1/1` exact SHA-256 duplicate detected, `1/1` perceptual dHash near-duplicate detected separately, `1/1` low-quality asset flagged, distinct assets preserved → **`100%` (`1.0000`) detection accuracy**.
