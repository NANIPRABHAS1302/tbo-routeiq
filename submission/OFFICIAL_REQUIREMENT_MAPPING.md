# TBO RouteIQ — Official VoyageHack 4.0 Requirement Mapping

**Project:** TBO RouteIQ — AI-Powered Multi-Supplier Inventory Consolidation, Product Matching & Intelligent Ranking  
**Tagline:** *One Inventory. Smarter Matching. Better Booking Decisions.*  
**Track:** Multi Supplier Optimization (TBO VoyageHack 4.0 — Round 2)  
**Team:** Catch Me If You Can (P. Lakshmi Narasimha Reddy & Chegireddy Pravallika Reddy)

---

## 1. Hotel Multi-Supplier Optimization Requirements

| Official Problem Area | RouteIQ Implementation | Code Module(s) | Measured / Verified Evidence |
|---|---|---|---|
| **Duplicate hotel listing consolidation** | Hybrid Property Entity Resolution combining normalized name/address/city/country, trusted ID checks (`GIATA`/external IDs), postal code, and Haversine GPS distance with hard cross-country/distance/branch guards & `REVIEW_REQUIRED` flagging | `src/routeiq/property_matcher.py` | **Precision 1.00, Recall 1.00, F1 1.00**, 92.31% 3-class exact accuracy (`n=13` synthetic benchmark pairs; zero false merges across distinct branches/countries) |
| **Equivalent room-type matching** | Two-stage commercial deduplication: **14+ hard commercial compatibility attributes** (including `payment_terms` & unknown-status guards) + **adversarial near-miss & negation guards** evaluated strictly BEFORE TF-IDF/ONNX semantic similarity | `src/routeiq/dedup.py` | **0 false merges** across **580** Phase 1 synthetic pairs + **0 false merges** across **58** independent Step 2 holdout pairs (**100% precision / 100% recall**); `no_embeddings` ablation drops recall to **51.9%** |
| **Property content enrichment** | Multi-supplier field merging with provenance tracking, non-empty field precedence, amenity union, description quality selection, and completeness scoring (`0..1`) | `src/routeiq/content_enrichment.py` | Synthetic fixture completeness improved from **70.84% -> 95.84%** (**+25.00 pp**) |
| **Property image enrichment** | Resolution/aspect-ratio quality scoring, exact **SHA-256** duplicate detection separated from perceptual **dHash** near-duplicate detection, and ordered primary gallery curation | `src/routeiq/image_enrichment.py` | **100% detection accuracy** (`n=5` Pillow fixtures: exact duplicate, near-duplicate, and low-resolution asset detected separately) |
| **Price & availability comparison** | Unified comparable-offer matrix comparing complete occupancy-adjusted payable totals in integer minor units (room + extra adult + child age slabs + meal + mandatory fees + tax) across equivalent supplier offers | `src/routeiq/pricing.py`, `src/routeiq/api.py`, `static/js/compare.js` | Evaluated in 10-seed x 150-search price competitiveness benchmark (`experimental_adaptive_top_k` cuts mean regret **3.347% -> 2.324%**; cheapest recall **30.33% -> 44.67%**) |
| **Cancellation conditions & payment terms** | Hard compatibility gates on `refundable`, `cancel_deadline_hrs`, and `payment_terms` (missing/unknown preserved as `Unknown` and never silently merged with known terms); live sandbox cancellation metadata preserved | `src/routeiq/dedup.py`, `src/routeiq/integrations/normalizer.py` | Official TBO Sandbox read-only run: **100.0%** cancellation policy coverage; **0.0%** payment-term coverage preserved cleanly as `None` / `Unknown` |
| **Supplier reliability & utilization** | LightGBM + bounded decaying ε-greedy Top-K router (`16 -> 5`) with per-supplier RPM token buckets, circuit breakers, API key failover (`401/429`), and contractual exposure floors (`SUP_06`, `SUP_11`) | `src/routeiq/router.py`, `src/routeiq/rate_limiter.py`, `src/routeiq/auth.py` | Frozen 30-seed synthetic benchmark (`routeiq_decaying_eps`): **68.75%** supplier calls saved, **0.0** RPM throttles vs. **23.5** in throttled All-16, Search p95 **748.1 ms** vs. **1,523.5 ms**, L2B **17.41:1** vs. **53.35:1** |
| **Relevant listing-page ranking** | Customer-facing transparent multi-factor listing ranker (distinct from internal supplier EV ranker) balancing price competitiveness, cancellation flexibility, supplier reliability, content/image richness, star/review quality, and proximity | `src/routeiq/listing_ranker.py`, `src/routeiq/ranker.py` | Independent latent-utility evaluation (`40 queries x 15 items`): **NDCG@10 = 0.9061**, **P@5 = 0.9450** vs. Price-Only (**0.8245 / 0.9050**) and Random (**0.6935 / 0.7550**) |
| **Booking recovery & reliability** | TTL backup offer cache, **1-hop revalidated failover**, explicit `price_delta` agent consent, strict `idempotency_key` deduplication, `AMBIGUOUS_CHECK` timeout reconciliation, and `correlation_id` audit trail | `src/routeiq/cache_failover.py` | **97.74%** (`[95.50%, 99.99%]`) 1-hop failover recovery (`routeiq_decaying_eps`); `no_failover` ablation loses **₹1,473.5 / 1k searches** in realised profit |

---

## 2. Sightseeing & Experiences Optimization Requirements

| Official Problem Area | RouteIQ Implementation | Code Module(s) | Measured / Verified Evidence |
|---|---|---|---|
| **Duplicate attraction identification & tour matching** | Commercial sightseeing matcher enforcing hard compatibility gates on attraction identity, date, transfer inclusion, meal inclusion, duration tolerance, access type, cancellation policy, currency, and language | `src/routeiq/sightseeing_matcher.py`, `src/routeiq/sightseeing.py` | **Precision 1.00, Recall 1.00, F1 1.00** across `n=13` synthetic adversarial sightseeing pairs (**30** attractions, **90** commercial products, **150** synthetic supplier offers) |
| **Transfer & meal inclusion differentiation** | Strict hard-gate mismatch rejection between `Transfer Included` vs. `No Transfer` and `Meal Included` vs. `No Meal` (zero unsafe merging of lower-priced bare tickets with bundled tours) | `src/routeiq/sightseeing_matcher.py` | Verified in unit tests (`tests/test_phase3_6_multisupplier.py`) and side-by-side Compare Offers UI |
| **Activity options, duration & access types** | Structured SQLite catalog (`sightseeing_products`, `sightseeing_inclusions`, `sightseeing_time_slots`, `sightseeing_supplier_offers`) differentiating Skip-the-Line / VIP / Standard access, duration hours, and time slots | `src/routeiq/db.py`, `src/routeiq/sightseeing.py`, `static/js/sightseeing.js` | Dedicated Sightseeing & Experiences search tab, filters, comparison drawer, and synthetic checkout flow |
| **Recommended experience ranking** | Customer-facing experience ranking using normalized price value, cancellation flexibility, transfer/meal richness, review score, and reliability with human-readable explanation badges | `src/routeiq/listing_ranker.py`, `src/routeiq/sightseeing.py` | Integrated into Sightseeing & Experiences portal and Admin Ranking Inspector |

---

## 3. Official TBO Hotel API v2.1 Read-Only Sandbox Alignment

| Verification Criterion | Implementation | Status |
|---|---|---|
| **Authorized read-only integration** | Dedicated `src/routeiq/integrations/` package (`config.py`, `tbo_hotel.py`, `tbo_air.py`, `normalizer.py`, `inventory_manager.py`, `service.py`) calling ONLY `CityList`, `TBOHotelCodeList`, `Hoteldetails`, and `Search` | **Verified live** (`1,137` IN cities, `4,674` Bengaluru codes, `15` normalized hotels / `69` offers in `USD`) |
| **Strict transactional safety** | `Book`, `Cancel`, payment, and transactional `PreBook` disabled (`booking_enabled = False`, `READ-ONLY · BOOKING DISABLED`) | **Enforced in backend & UI** |
| **Strict source separation** | Explicit `SYNTHETIC`, `TBO_API`, and `HYBRID_EVALUATION` modes; `TBO_API` mode **never** silently substitutes simulated hotels on error/timeout; synthetic 16-supplier savings are **never** recomputed from single-feed TBO Sandbox calls | **Verified in pytest & live Playwright Chromium** |
| **Credential hygiene** | Loaded strictly from git-ignored `.env`; never logged, rendered, committed, or returned by any endpoint (`username_masked` only, passwords omitted) | **Verified via automated leak scan** |
