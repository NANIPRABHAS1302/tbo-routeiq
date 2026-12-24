# Official TBO Hotel API v2.1 Integration Guide (Phase 3.7)

> **Security & Safety Notice:** This document contains **zero** credentials, passwords, usernames, tokens, Authorization headers, or raw private payloads. Real hotel/flight booking, cancellation, payment, and transactional `PreBook` execution remain **strictly disabled** (`booking_enabled = False`).

---

## 1. Supported Read-Only Endpoints

Documented TBO Holidays Hotel API v2.1 JSON REST endpoints (`api.tbotechnology.in/TBOHolidays_HotelAPI`, HTTP Basic Auth, TLS verified, bounded connect/read timeouts):

| Endpoint | HTTP Method | Purpose | Read-Only Status |
| :--- | :---: | :--- | :---: |
| `/CityList` | `POST` | Destination city code resolution (`CountryCode: "IN"`) & minimal auth check | **VERIFIED WITH OFFICIAL API** |
| `/TBOHotelCodeList` | `POST` | City hotel codes & basic static metadata (`CityCode`, `IsDetailedResponse`) | **VERIFIED WITH OFFICIAL API** |
| `/Hoteldetails` | `POST` | Property descriptions, facilities, images, address & coordinates | **VERIFIED WITH OFFICIAL API** |
| `/Search` | `POST` | Live room availability, fares, taxes, meal inclusions, refundability & cancellation policies | **VERIFIED WITH OFFICIAL API** |
| `/Book`, `/Cancel`, transactional `/PreBook` | — | Financial / reservation mutations | **DISABLED BY POLICY** |

### Isolated TBO Air Readiness (`src/routeiq/integrations/tbo_air.py`)
- Supports documented agency auth validation (`https://xmloutapi.tboair.com/API/V1/Authenticate/ValidateAgency`) when `TBO_AIR_*` env vars are supplied, without exposing `TokenId` or coupling with Hotel API integration.
- Current `.env` status: Air credentials `MISSING` (`NOT_CONFIGURED` / `NOT TESTED`).

---

## 2. Environment Configuration Variable Names (Placeholders in `.env.example`)

| Variable Name | Purpose | Local `.env` Status |
| :--- | :--- | :---: |
| `TBO_HOTEL_BASE_URL` | Official TBO Hotel API base URL (`http://api.tbotechnology.in/TBOHolidays_HotelAPI`) | `CONFIGURED` |
| `TBO_HOTEL_USERNAME` | TBO Hotel API Basic Auth username | `CONFIGURED` |
| `TBO_HOTEL_PASSWORD` | TBO Hotel API Basic Auth password | `CONFIGURED` |
| `TBO_HOTEL_ENABLED` | Enable live TBO Hotel API adapter | `CONFIGURED` |
| `TBO_PROVIDER_ENV` | Optional explicit environment (`sandbox` / `production`) | Inferred `sandbox` from host |
| `TBO_API_TIMEOUT_SECONDS` | Bounded read timeout (default `10.0s`) | Default `10.0s` |
| `TBO_AIR_AUTH_URL` / `TBO_AIR_USERNAME` / `TBO_AIR_PASSWORD` | Optional isolated TBO Air auth | `MISSING` |
| `ROUTEIQ_DATA_SOURCE_MODE` | Initial inventory mode (`SYNTHETIC` \| `TBO_API` \| `HYBRID_EVALUATION`) | Default `SYNTHETIC` |

---

## 3. Authentication & Error Classification

`src/routeiq/integrations/tbo_hotel.py` strictly separates **HTTP status** from **application-level `Status.Code`**:
- `HTTP 200` + `Status.Code == 200` → `CONNECTED` (`app_success = True`)
- `HTTP 200` + `Status.Code == 201` → `CONNECTED` (`app_success = True`, valid empty room availability)
- `HTTP 401` or `Status.Code == 401` → `AUTHENTICATION_FAILED` (never retried!)
- `HTTP 403` or `Status.Code == 403` → `ACCESS_RESTRICTED`
- `HTTP 429` → `RATE_LIMITED`
- `HTTP 400`/`422` or invalid JSON → `INVALID_REQUEST_SCHEMA`
- Timeout / network failure → `NETWORK_UNAVAILABLE`
- `HTTP 5xx` → `PROVIDER_UNAVAILABLE` (single controlled transient retry for read-only calls only)

---

## 4. Response Normalization (`src/routeiq/integrations/normalizer.py`)

- **Currency Preservation:** Official TBO `/Search` responses returned `Currency: "USD"` — preserved verbatim without silent FX conversion.
- **Commercial Term Preservation:** Maps `TotalFare` (tax-inclusive total payable), `TotalTax`, `base_price = TotalFare - TotalTax`, `IsRefundable`, `CancelPolicies` deadline, and `MealType`/`Inclusion`.
- **Unknown vs. Unavailable:** Fields omitted by TBO (e.g., `PaymentType`, `offer_expiry`) stay explicitly `None` (`unknown`), never fabricated.
- **Anti-Double-Charge Protection:** Sets `quote_includes_occupancy = True` and `quote_includes_meal = True` so local occupancy/meal surcharges are never re-added to TBO quotes.
- **Honest Aggregation:** Aggregated TBO responses carry `provider_name = "TBO_HOTEL_API"` and never fabricate 16 independent live suppliers.

---

## 5. Three Explicit Data Source Modes

| Mode | Display Label | Behavior |
| :--- | :--- | :--- |
| `SYNTHETIC` | `SIMULATED SUPPLIER INVENTORY` | Existing 16-supplier simulator & untouched 30-seed benchmarks |
| `TBO_API` | `TBO SANDBOX INVENTORY` | Authorized TBO Hotel API inventory ONLY; shows explicit unavailable state on failure — **never silently substitutes synthetic data** |
| `HYBRID_EVALUATION` | `HYBRID EVALUATION` | Clearly separated Official TBO Sandbox cards alongside Simulated 16-Supplier experiments |

---

## 6. Sanitized Official API Validation Evidence

Measured against `api.tbotechnology.in/TBOHolidays_HotelAPI` (sandbox/staging environment, read-only requests):

| Request Type | HTTP Status | App Status | Returned Records | Measured Latency |
| :--- | :---: | :---: | :---: | :---: |
| `POST /CityList` (`CountryCode=IN`) | `200` | `Code 200 (Success)` | `1,137` cities (`Bengaluru = 111124`) | `1,567.3 ms` |
| `POST /TBOHotelCodeList` (`CityCode=111124`) | `200` | `Code 200 (Success)` | `4,674` Bengaluru hotels | `2,452.6 ms` |
| `POST /Hoteldetails` (`3` codes) | `200` | `Code 200 (Successful)` | `3` full profiles (images, facilities, coords) | `685.1 ms` |
| `POST /Search` (`40` Bengaluru codes, 2A, 2N) | `200` | `Code 200 (Successful)` | **`17` hotels / `76` room offers** (`Currency: USD`) | `2,988.9 ms` |
| End-to-End `IntegrationService.fetch_tbo_hotel_cards()` (`35` Bengaluru codes + `/Hoteldetails`) | `200` | `CONNECTED` | **`15` normalized hotels / `69` room offers** (`100%` avail, `100%` cancel, `0%` payment_terms, `33.3%` image/amenity) | `2,762.2 ms` |

---

## 7. Transaction Restrictions & Synthetic vs. Official Differences

- **Zero Financial Liability:** `POST /api/integrations/book` returns HTTP `403`, and `TBOHotelProvider.execute_booking()` raises `PermissionError`. Synthetic backup inventory is never used to fulfill a real supplier booking.
- **Unsupported Filters Disclosed:** TBO `/Search` does not expose AC/Non-AC room flags or Veg/Jain kitchen filters; the Hotel Search UI discloses this explicitly when `TBO_API` or `HYBRID_EVALUATION` mode is active.
- **Executive Separation:** The Executive Hub strictly separates **A. Synthetic Prototype Benchmark** (`data/outputs/metrics.json`) from **B. Official TBO API Validation** (`/api/integrations/executive-summary`).
