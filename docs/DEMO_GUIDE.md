# TBO RouteIQ — Reproducible Demo Guide

This guide provides a **2-minute live judge demonstration workflow** plus instructions for safe local demo account provisioning and optional external provider configuration.

---

## 1. Local Setup & Safe Demo Provisioning (30 Seconds)

```powershell
cd C:\Projects\tbo-routeiq
.\.venv\Scripts\python.exe scripts\seed_demo_accounts.py --generate-local
.\.venv\Scripts\uvicorn.exe routeiq.api:app --reload --port 8000
```

- Freshly generated local credentials for all 5 roles (`guest`, `travel_agent`, `hotel_owner`, `admin`, `executive`) are printed locally and written inside `_local_logs/` (git-ignored—never committed to Git).
- Open **`http://127.0.0.1:8000/`**.
- Open the standalone offline architecture animation viewer anytime by opening [docs/architecture/index.html](architecture/index.html) directly in a browser.

---

## 2. Two-Minute Live Judge Demonstration Script

### 0:00 – 0:30 · Intelligent Search, Calendar, Occupancy & Dynamic Pricing (Guest / Agent)
1. Sign in with the generated **Travel Agent** or **Guest** account (notice clean Obsidian & Crimson login modal, Argon2id session auth, and honest external provider status).
2. On **Explore Hotels**, open the **Dual-Month Date-Range Calendar**, select a 3-night stay, and open the **Guests & Rooms Selector** (`3 Adults, 1 Child (age 8), 1 Room`).
3. Click **Search Hotels**. Expand the **Supplier Routing Trace** to show real `16 → 5` supplier selection (`Green: Selected`, `Amber: Floor/Limited`, `Grey: Skipped`, `0 Incompatible Merges`).
4. Open **View Details & Rooms** on *Grand Bengaluru Residency* and toggle **Meal Plan (`BB`)** and **Extra Bed** to show the authoritative server-side minor-unit price breakdown (`Room Charges`, `Additional Adult`, `Child Charges`, `Meal Plan`, `Extras`, `Taxes & Fees`, `Final Payable Amount`).

### 0:30 – 1:00 · 1-Hop Revalidated Failover, Corridor Stopovers & Travel Assistant
5. Trigger a **Checkout** with simulated primary failure or price jump (`Select Room → Checkout Drawer`) to demonstrate live 1-hop backup revalidation, explicit `price_delta` consent prompt, stable `idempotency_key`, and matching `correlation_id`.
6. Open **Route Planner** and click **`Bengaluru → Hyderabad (NH 44)`** to show OSRM highway routing across the 1,651-hotel SQLite catalog with interactive junction stops and dark Leaflet map.
7. Open **Travel Assistant**, click **Simulated Journey Mode (Demo)** to show honest Haversine straight-line distance (`not road distance`), threshold alerts (`50 km / 25 km`), and real nearby SQLite hotels. Open the **Notification Bell** to show persisted deduplicated alerts.

### 1:00 – 1:30 · Hotel-Owner Inventory Sync & Admin Governance
8. Sign in as the **Hotel Owner** (`14-module sidebar`): show the live **Dashboard** KPIs reflecting the guest's booking, open **Room Management** and **Room Allocation**, advance the reservation (`Check-In → Check-Out`), and inspect the auto-created **Housekeeping** task.
9. Sign in as **Administrator**: open **Administration** to inspect the **16-Supplier Health & RPM Matrix**, edit **Routing Settings** (demonstrate inline HTTP 422 validation on out-of-range input), and filter the **Event Timeline** by the exact `correlation_id` from step 5.

### 1:30 – 2:00 · Executive 30-Seed Synthetic Benchmarks & Architecture Viewer
10. Sign in as **Executive**: show **Business Analytics** powered live from `data/outputs/metrics.json` (`SYNTHETIC_PROTOTYPE_BENCHMARK · 30 seeds · Student-t 95% CIs`):
    - **68.75% Supplier Calls Saved** (`16 → 5`, `0.0` RPM throttles vs. `23.5` throttled on `all_suppliers`)
    - **748.1 ms Search p95** (`-50.9%` vs. `1,523.5 ms` broadcast)
    - **₹11,655.4 Realised Profit / 1k searches** (`routeiq_decaying_eps`, vs. `₹10,073.0` without failover and `₹8,158.7` without EV ranking)
    - **0 / 580 + 0 / 58 False Room Merges** across Phase 1 and independent Step 2 holdout sets
    - Transparently highlight trade-offs (coverage vs. fan-out, Supplier L2B vs. Customer L2B) and the 4-phase rollout roadmap.

---

## 3. Pending External Integrations Configuration Reference

All optional external providers remain disabled cleanly (`configured: false`, HTTP `503`) until configured via `.env` (copy from `.env.example`):

| Integration | Required Environment Variables | Current Local Status |
| :--- | :--- | :--- |
| **Google OAuth / OIDC (`authlib`)** | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` | Pending external OAuth credentials |
| **Live SMS OTP (`Twilio`)** | `SMS_PROVIDER=twilio`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`, `ROUTEIQ_OTP_SECRET` | Pending live SMS provider credentials (unit-tested via injectable test sender hook) |
| **Email Password Recovery (SMTP)** | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL` | Pending SMTP server credentials (no fake reset flow) |
| **WebAuthn Passkeys (`py_webauthn`)** | `ROUTEIQ_WEBAUTHN_RP_ID`, `ROUTEIQ_WEBAUTHN_RP_NAME`, `ROUTEIQ_WEBAUTHN_ORIGIN` | Server endpoints implemented & tested; cross-device hardware verification requires HTTPS origin |
| **OSRM / Overpass POIs** | None (public endpoints with attribution + timeouts) | Live when online; automatic offline polyline / unavailable fallback when offline |
