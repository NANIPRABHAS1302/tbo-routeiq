# TBO RouteIQ — Mathematical Formulations

**Project:** TBO RouteIQ — AI-Powered Multi-Supplier Inventory Consolidation, Product Matching & Intelligent Ranking  
**Verification Note:** Every formula below maps directly to implemented code in `src/routeiq/` and audited benchmark metrics in `data/outputs/metrics.json` and `data/outputs/phase_3_6/evaluation.json`.

---

## 1. Conditional Expected Net Contribution (Internal Supplier Ranker — `src/routeiq/ranker.py`)

Failure costs occur **only when a booking is actually attempted**, never on unbooked searches. Therefore, Expected Net Contribution is conditioned strictly on booking probability $P_{\text{book}}$:

$$\text{EV}(o) = P_{\text{book}}(o) \cdot \Big[ (1 - p_{\text{fail}}(o)) \cdot \big(P_{\text{sell}} - C_{\text{net}} - F_{\text{fees}} - L_{\text{cancel}}\big) - p_{\text{fail}}(o) \cdot C_{\text{fail}} \Big]$$

Where:
- $P_{\text{book}}(o) \in [0, 1]$: predicted booking conversion probability for offer $o$.
- $p_{\text{fail}}(o) \in [0, 1]$: predicted checkout/supplier confirmation failure probability.
- $P_{\text{sell}}$: tax-inclusive customer sell price; $C_{\text{net}}$: supplier net cost; $F_{\text{fees}}$: payment/gateway fees; $L_{\text{cancel}}$: expected cancellation loss; $C_{\text{fail}}$: operational & customer-churn cost of a failed booking attempt.

### Commercial Guardrails (Ranking Score Only)
To prevent pricing distortion without corrupting reported EV:
- **Margin floor filter:** Reject offers where $(P_{\text{sell}} - C_{\text{net}} - F_{\text{fees}}) / P_{\text{sell}} < m_{\min}$.
- **Soft price-cap penalty (in `rank_score` only, never subtracted from reported $\text{EV}$):**
  $$\text{RankScore}(o) = \text{EV}(o) - \lambda_{\text{cap}} \cdot \max\!\big(0,\; P_{\text{sell}} - P_{\text{anchor}} \cdot r_{\max}\big)$$

---

## 2. Contextual Top-K Supplier Routing (`src/routeiq/router.py`)

Given eligible suppliers $\mathcal{S}_{\text{elig}} \subseteq \{1,\dots,16\}$ (after removing circuit-open and RPM-exhausted suppliers), select subset $A_t$ of size $K$ (default $K=5$):

1. **Contractual Exposure Floors:** Mandatory reservation of contracted suppliers (e.g., `SUP_06`, `SUP_11`) whenever their rolling exposure share falls below floor $\phi_s$.
2. **Exploitation Score:** LightGBM regressor predicts expected offer utility $\hat{u}(x_t, s)$ from query context $x_t$ (destination, lead time, nights, demand tier, historical rolling supplier latency/reliability/win rate).
3. **Bounded Decaying $\varepsilon$-Greedy Exploration:**
   $$\varepsilon_t = \max\!\big(\varepsilon_{\min},\; \varepsilon_0 \cdot \gamma^{t}\big), \quad \varepsilon_0 = 0.20,\; \varepsilon_{\min} = 0.03$$
   With probability $\varepsilon_t$, one non-floor slot explores an under-sampled eligible supplier to detect supplier drift; remaining slots exploit top $\hat{u}(x_t, s)$.
4. **Experimental Adaptive Top-K (Phase 3.6 Research Extension):** Dynamically expands $K$ from $5 \to 8$ on high-value or high-dispersion queries, reducing mean price regret from $3.347\% \to 2.324\%$ at a $7.18$-call average ($55.14\%$ calls saved).

---

## 3. Commercially Safe Room Deduplication (`src/routeiq/dedup.py`)

Two room offers $a, b$ are merged if and only if **all three gates pass**:

$$D(a, b) = 1 \iff H(a, b) = 1 \;\land\; N(a, b) = 0 \;\land\; \text{sim}(a, b) \ge \tau$$

Where:
- $H(a, b) = 1$: **Hard Commercial Compatibility Gate** requires exact match across `hotel_id`, `check_in`, `check_out`, `adults`, `children_ages`, `meal_plan`, `refundable`, `cancel_deadline_hrs`, `bed_type`, `view`, `smoking`, `accessible`, `currency`, `tax_inclusive`, and `payment_terms`. **Unknown-status rule:** If either side is `None`/`unknown` on a commercial term while the other is known, $H(a,b)=0$ (when in doubt, never merge).
- $N(a, b) = 0$: **Adversarial Near-Miss & Negation Guard** explicitly detects polarity conflicts (e.g., `"non-refundable"` vs. `"refundable"`, `"no breakfast"` vs. `"breakfast"`, `"non-smoking"` vs. `"smoking"`) and room/view tier mismatches (`Club`/`Suite`/`Deluxe`/`Sea View` vs. `City View`).
- $\text{sim}(a, b) \ge \tau$: Cosine similarity over ONNX INT8 MiniLM embeddings (or deterministic token/TF-IDF fallback).

---

## 4. Hotel Property Entity Resolution (`src/routeiq/property_matcher.py`)

For candidate listings $p_1, p_2$:
1. **Hard Veto Gates:** Conflicting normalized country codes, Haversine distance $> d_{\max}$ (when both GPS coordinates are valid — missing GPS is never treated as $0\text{ km}$), or distinct named locality/chain branches (e.g., Airport vs. Whitefield) immediately return `DISTINCT`. Conflicting trusted external IDs (e.g., conflicting GIATA IDs) return `REVIEW_REQUIRED`.
2. **Weighted Evidence Score:**
   $$S_{\text{prop}}(p_1, p_2) = w_{\text{name}}\,s_{\text{name}} + w_{\text{addr}}\,s_{\text{addr}} + w_{\text{geo}}\,s_{\text{geo}} + w_{\text{postal}}\,s_{\text{postal}} + w_{\text{id}}\,s_{\text{id}}$$
   Classified into `MATCHED` ($S \ge \theta_{\text{match}}$), `REVIEW_REQUIRED` ($\theta_{\text{review}} \le S < \theta_{\text{match}}$), or `DISTINCT` ($S < \theta_{\text{review}}$).

---

## 5. Sightseeing Commercial Matching (`src/routeiq/sightseeing_matcher.py`)

$$D_{\text{ss}}(a, b) = 1 \iff H_{\text{ss}}(a, b) = 1 \;\land\; \text{sim}_{\text{title}}(a, b) \ge \tau_{\text{ss}}$$

Where $H_{\text{ss}}(a,b) = 1$ requires strict compatibility on `attraction_id` (or normalized attraction entity), `date`, `transfer_included`, `meal_included`, `access_type` (Standard / Skip-the-Line / VIP), `cancellation_policy`, `currency`, `language`, and $|\text{duration}_a - \text{duration}_b| \le \Delta_{\max}$.

---

## 6. Dynamic Occupancy Pricing in Minor Units (`src/routeiq/pricing.py`)

All monetary calculations use integer minor units (e.g., paise / cents) to prevent floating-point drift:

$$T_{\text{payable}} = R \cdot N \cdot \Big( B_{\text{room}} + A_{\text{extra}} \cdot r_{\text{adult}} + \sum_{c \in \text{children}} f_{\text{child}}(\text{age}_c) + M_{\text{meal}} \Big) + E_{\text{extras}} + F_{\text{mandatory}} + \text{Tax}$$

Where $R$ is room count, $N$ is nights, $A_{\text{extra}} = \max(0, A_{\text{per\_room}} - A_{\text{included}})$, and $f_{\text{child}}(\text{age}_c)$ applies property/supplier-specific complimentary, child-rate, or extra-bed slabs. For external TBO Sandbox quotes where occupancy/meals are already bundled into `TotalFare`, RouteIQ preserves the authoritative provider total without double-charging.

---

## 7. Customer-Facing Listing Ranking (`src/routeiq/listing_ranker.py`)

Distinct from internal supplier EV ranking, customer-facing listing ranker scores consolidated properties/experiences on traveler utility:

$$U_{\text{list}}(i) = w_p\,s_{\text{price}}(i) + w_c\,s_{\text{cancel}}(i) + w_r\,s_{\text{reliability}}(i) + w_q\,s_{\text{content+img}}(i) + w_s\,s_{\text{rating}}(i) + w_d\,s_{\text{proximity}}(i)$$

Evaluated against **independent latent traveler utility ground truth** (0..3 relevance grades) using:

$$\text{NDCG}@k = \frac{\text{DCG}@k}{\text{IDCG}@k}, \quad \text{DCG}@k = \sum_{j=1}^{k} \frac{2^{\text{rel}_j} - 1}{\log_2(j + 1)}$$

---

## 8. Key Audited Evaluation KPIs (`src/routeiq/metrics.py` & `data/outputs/phase_3_6/evaluation.json`)

- **Supplier Calls Saved %:** $\big(1 - \frac{\text{Attempted Calls}}{16 \cdot N_{\text{searches}}}\big) \times 100$. RPM-throttled calls are tracked **separately** and never counted as calls saved.
- **Supplier Look-to-Book (L2B):** $\frac{\text{Total Attempted Supplier Calls}}{\text{Total Confirmed Bookings}}$ (e.g., $17.41:1$ for `routeiq_decaying_eps` vs. $53.35:1$ for throttled All-16; equivalent Customer L2B $\approx 3.41:1$ searches/booking).
- **Realised Profit per 1,000 Searches:** $\frac{1000}{N_{\text{searches}}} \sum_{t} \big(\text{Realised Net Contribution}_t - \text{Realised Failure Cost}_t\big)$.
- **Realised Kept Margin %:** $\frac{\sum \text{Realised Net Contribution} - \sum \text{Failure Cost}}{\sum \text{Confirmed Gross Sell Revenue}} \times 100$.
- **Price Regret % (Phase 3.6):** $\frac{P_{\text{selected\_equiv}} - P_{\text{oracle\_cheapest\_equiv}}}{P_{\text{oracle\_cheapest\_equiv}}} \times 100$ computed strictly over equivalent room & policy offers.
- **95% Confidence Intervals:** Student-$t$ interval across $n=30$ seeds ($df=29$, $t_{0.975,29}=2.0452$): $\bar{x} \pm t_{0.975,29} \cdot \frac{s}{\sqrt{30}}$.
