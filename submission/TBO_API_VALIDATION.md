# TBO RouteIQ — Official TBO Hotel API v2.1 Sandbox Validation Report

**Integration Scope:** Strictly Read-Only Search & Static Metadata Validation  
**Provider Environment:** Official TBO Holidays Hotel API v2.1 Sandbox (`api.tbotechnology.in/TBOHolidays_HotelAPI`)  
**Safety Policy:** `Book`, `Cancel`, payment, and transactional `PreBook` are **hard-disabled** (`booking_enabled = False`). Zero credentials are stored in code, logs, screenshots, or Git.

---

## 1. Sanitized Configuration Verification

| Configuration Parameter | Environment Variable | Status | Notes |
|---|---|---|---|
| Hotel API Base URL | `TBO_HOTEL_BASE_URL` | `CONFIGURED` | Validated HTTPS host (`api.tbotechnology.in/TBOHolidays_HotelAPI`) |
| Hotel API Username | `TBO_HOTEL_USERNAME` | `CONFIGURED` | Masked in all API responses (`username_masked` only) |
| Hotel API Password | `TBO_HOTEL_PASSWORD` | `CONFIGURED` | Never serialized, logged, or returned by any endpoint |
| Hotel API Enablement | `TBO_HOTEL_ENABLED` | `CONFIGURED` | Read-only mode enabled locally; defaults `false` in `.env.example` |
| Air Auth Endpoint | `TBO_AIR_AUTH_URL` | `ISOLATED` | Separate `tbo_air.py` client; does not impact Hotel API availability |
| Default Inventory Mode | `ROUTEIQ_DATA_SOURCE_MODE` | `SYNTHETIC` | App runs cleanly out-of-the-box without `.env` credentials |

---

## 2. Verified Live Read-Only Endpoint Results (Bengaluru Sandbox Test)

| Endpoint | HTTP Method | Request Scope | HTTP / App Status | Observed Count | Measured Latency | Key Observations |
|---|---|---|---:|---:|---:|---|
| `/CityList` | `POST` | `CountryCode = IN` | `200` / `Code 200` | **`1,137` Indian cities** | `1,567.3 ms` | Resolved Bengaluru -> `CityCode = 111124` |
| `/TBOHotelCodeList` | `POST` | `CityCode = 111124` | `200` / `Code 200` | **`4,674` Bengaluru hotel codes** | `2,452.6 ms` | Validated live property code directory |
| `/Hoteldetails` | `POST` | `3` Bengaluru hotel codes | `200` / `Code 200` | **`3` full property profiles** | `685.1 ms` | Returned facilities, coordinates, addresses, and image URLs |
| `/Search` | `POST` | `40` Bengaluru codes (2A, 2N) | `200` / `Code 200` | **`17` hotels / `76` room offers** | `2,988.9 ms` | Native currency **`USD`** returned and preserved verbatim |
| **End-to-End `IntegrationService`** | Internal (`35` codes + `/Hoteldetails`) | `fetch_tbo_hotel_cards()` | `CONNECTED` | **`15` normalized hotels / `69` offers** | `2,762.2 ms` | Normalized into RouteIQ offer schema with `booking_enabled = False` |

---

## 3. Honest Field Coverage Telemetry (End-to-End Normalized Sandbox Payload)

| Commercial / Content Field | Observed Coverage | RouteIQ Handling Policy |
|---|---:|---|
| Availability & Room Offers | **`100.0%`** | Normalized into comparable room offers per hotel |
| Cancellation Policy / Refundability | **`100.0%`** | Preserved verbatim from sandbox response |
| Native Currency (`USD`) | **`100.0%`** | Preserved without fabricated FX conversion |
| Payment Terms (`pay_now` / `pay_at_hotel`) | **`0.0%`** | Preserved honestly as `None` / **`Payment: Unknown`** (never fabricated; blocked from unsafe cross-term merging) |
| Image & Amenity Enrichment | **`33.3%`** | Enriched from `/Hoteldetails` where available; clean local fallback SVG when provider omits photos |

---

## 4. Architectural Separation & Non-Substitution Guarantees

1. **Three Explicit Inventory Modes (`src/routeiq/integrations/inventory_manager.py`):**
   - `SYNTHETIC`: Uses the 1,651-hotel SQLite catalog + 16-supplier LightGBM/bandit simulator; skips live outbound TBO network calls for zero latency overhead.
   - `TBO_API`: Queries ONLY the authorized TBO Hotel API v2.1 Sandbox. **Never silently substitutes simulated hotels** if the sandbox times out or returns no availability.
   - `HYBRID_EVALUATION`: Displays live TBO Sandbox cards and simulated multi-supplier cards in clearly separated panels with distinct source badges (`TBO SANDBOX INVENTORY` vs. `SIMULATED SUPPLIER INVENTORY`).
2. **Zero Metric Contamination:**
   - Single-feed TBO Sandbox searches are **never** used to fabricate 16-supplier routing savings or L2B ratios.
   - Executive Hub separates **A. Synthetic Prototype Benchmarks** from **B. Official TBO API Validation**.
3. **Zero Occupancy/Meal Double-Charging:**
   - External TBO quotes carry authoritative bundled `TotalFare` + `TotalTax` and are never re-multiplied by local synthetic occupancy or meal surcharges.
4. **Fresh Checkout Resilience:**
   - Verified in an isolated temporary clone with no `.env` and no `TBO_*` environment variables: the application starts cleanly in `SYNTHETIC` mode (`tbo_configured: False`, `mode: SYNTHETIC`).
