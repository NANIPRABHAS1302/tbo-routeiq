# Sightseeing & Experiences Multi-Supplier Optimization

## 1. Synthetic Sightseeing Inventory Database (`src/routeiq/sightseeing_seed.py`)

Added via idempotent SQLite migrations (`PRAGMA foreign_keys = ON`) without altering any existing `1,651` hotel records:

| Table | Purpose |
| :--- | :--- |
| `attractions` | Canonical attractions across 5 destinations (`Bengaluru`, `Hyderabad`, `Goa`, `Dubai`, `Singapore`) and all 9 official categories |
| `sightseeing_products` | Commercial experience definitions (standard entry, skip-the-line guided + shared transfer, premium full-day VIP + private transfer + lunch) |
| `sightseeing_supplier_offers` | Multi-supplier synthetic offers (`is_synthetic = 1`, `data_label = 'SYNTHETIC_SUPPLIER_OFFER'`) including equivalent & deliberately incompatible pairs |
| `sightseeing_inclusions` | Structured included vs. excluded service lists per product |
| `sightseeing_time_slots` | Morning & afternoon departure slots with capacities |
| `sightseeing_inventory` | Date-level available units and status (`available`, `limited`, `sold_out`) |
| `sightseeing_match_groups` | Consolidated equivalent supplier offer groups |
| `sightseeing_bookings` | Idempotent (`UNIQUE(idempotency_key)`), server-validated minor-unit synthetic reservations |
| `sightseeing_reviews` | Verified synthetic guest ratings (with every 5th attraction intentionally unrated to verify missing-rating weight renormalization) |

### Seeded Catalog Statistics
- **Destinations:** `5` (Bengaluru, Hyderabad, Goa, Dubai, Singapore)
- **Categories Covered (`9/9`):** Historical Monuments, Museums, Theme Parks, Adventure, Wildlife, Guided City Tours, Water Activities, Cultural Experiences, Observation Decks
- **Distinct Synthetic Attractions:** **`30`**
- **Commercial Products:** **`90`** (`3` tiers per attraction)
- **Supplier Offers:** **`150`** (`5` supplier variants per attraction — 2 equivalent standard-entry offers + 3 commercially distinct upgraded/policy variants)
- **Consolidated Match Groups:** **`30`**

---

## 2. Two-Stage Sightseeing Matcher (`src/routeiq/sightseeing_matcher.py`)

1. **Stage A — Canonical Attraction Identity:** Verifies matching normalized destination, attraction ID or RapidFuzz name similarity ($\ge 0.80$), and geographic proximity ($\le 2.5\text{ km}$ when coordinates exist).
2. **Stage B — Commercial Experience Equivalence:** Normalizes duration expressions (`"2 hours" == "120 mins"`, `"half day" == 240`, `"full day" == 480`) and enforces exact equivalence across:
   - `activity_category`, `experience_variant`, `ticket_category` (adult vs child), `access_type` (standard vs skip-the-line vs premium/VIP)
   - `duration_minutes` (tolerance $\pm 15\text{ min}$), `start_time_validity`
   - `transfer_included`, `transfer_type` (none vs shared vs private), `pickup_area`
   - `meal_included`, `meal_type` (none vs lunch vs dinner)
   - `guided` (entry-only vs guided tour), `guide_language` (English vs Hindi vs audio)
   - `activity_options`, `age_restriction`, `refundable`, `cancel_deadline_hrs`, `payment_terms`, `currency`
   - Unknown commercial values NEVER merge.
3. **Stage B Semantic Check:** Lexical/RapidFuzz similarity runs strictly **after** all commercial checks pass; borderline title mismatches return `REVIEW_REQUIRED` rather than forcing merges.

### Independent Evaluation Results (`data/outputs/phase_3_6/evaluation.json`)
- **Sample Size:** `13` labelled pairs (`4` positive equivalents + `9` negative commercial incompatibility traps).
- **Precision:** **`1.0000`** · **Recall:** **`1.0000`** · **F1:** **`1.0000`** (`0` false merges).

---

## 3. Search, Detail & Idempotent Synthetic Booking

- **Endpoints:** `GET /api/sightseeing/search` (11 filters + 5 sort modes ranked via `listing_ranker.py`), `GET /api/sightseeing/{attraction_id}/detail`, `POST /api/sightseeing/book`, `GET /api/sightseeing/bookings`.
- **Idempotency:** Duplicate retries with the same `idempotency_key` return `status: "duplicate_replay"` with the original `booking_ref` and create zero duplicate rows.
- **Disclosure:** All sightseeing listings, fees, availability, and confirmations are explicitly labeled synthetic prototype data.
