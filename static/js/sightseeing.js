/**
 * Sightseeing & Experiences Search + Same-Product Supplier Comparison Module (Phase 3.6C & 3.6D).
 * - Dedicated Sightseeing search & 11-filter experience catalog ranked by listing_ranker.py
 * - Experience detail modal (Overview, Itinerary, Included/Excluded, Pickup, Eligibility,
 *   Cancellation, Same-Product Supplier Offers, Idempotent Synthetic Reservation)
 * - Dedicated Same-Product Supplier Comparison workspace (`#view-compare`) supporting
 *   multi-supplier comparison for ONE Hotel or ONE Sightseeing Attraction.
 */

import { api } from "./api-client.js";

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function fmtINR(val) {
  return `₹${Number(val || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
}

function fmtDur(mins) {
  const m = Number(mins || 0);
  if (m >= 420) return `Full Day (${Math.round(m / 60)}h)`;
  if (m >= 60) return `${(m / 60).toFixed(m % 60 === 0 ? 0 : 1)} hrs`;
  return `${m} mins`;
}

export function createSightseeingController({ onToast, onRequireAuth, onNavigate }) {
  let currentUser = null;
  let lastExperiences = [];
  let initialized = false;

  function setUser(u) {
    currentUser = u;
  }

  async function searchSightseeing() {
    const list = document.getElementById("ss-results-list");
    const heading = document.getElementById("ss-results-heading");
    if (!list) return;

    const params = {
      destination: document.getElementById("ss-dest")?.value || "all",
      activity_date: document.getElementById("ss-date")?.value || "2027-02-15",
      adults: document.getElementById("ss-adults")?.value || "2",
      children: document.getElementById("ss-children")?.value || "0",
      category: document.getElementById("ss-category")?.value || "all",
      duration_band: document.getElementById("ss-duration")?.value || "all",
      transfer_included: document.getElementById("ss-transfer")?.value || "all",
      meal_included: document.getElementById("ss-meals")?.value || "all",
      guide_language: document.getElementById("ss-lang")?.value || "all",
      access_type: document.getElementById("ss-access")?.value || "all",
      refundable: document.getElementById("ss-refundable")?.value || "all",
      sort_by: document.getElementById("ss-sort")?.value || "recommended",
    };
    const minB = document.getElementById("ss-min-budget")?.value;
    const maxB = document.getElementById("ss-max-budget")?.value;
    if (minB) params.min_budget = minB;
    if (maxB) params.max_budget = maxB;

    list.innerHTML = `<div class="card"><p class="muted">Comparing multi-supplier sightseeing offers...</p></div>`;
    const res = await api.searchSightseeing(params);
    if (!res.ok) {
      list.innerHTML = `<div class="card"><p class="muted">Unable to load sightseeing experiences.</p></div>`;
      return;
    }

    const exps = res.data.experiences || [];
    lastExperiences = exps;
    if (heading) {
      heading.textContent = `${exps.length} Consolidated Experiences (${params.destination === "all" ? "All 5 Destinations" : params.destination})`;
    }

    if (!exps.length) {
      list.innerHTML = `<div class="card"><p class="muted">No sightseeing experiences match the selected filters. Try clearing filters.</p></div>`;
      return;
    }

    list.innerHTML = exps
      .map((item) => {
        const m = item.metadata || {};
        const why = (item.why_recommended || []).slice(0, 2).join(" · ");
        return `
          <article class="card hotel-card ss-card">
            <div class="hotel-visual">
              <img src="${esc(m.image_url || "/static/img/hotel-exterior.svg")}" alt="${esc(item.title)} representative synthetic visual" class="hotel-img" />
              <span class="star-pill">${esc((m.category || "").replace(/_/g, " "))}</span>
              <span class="visual-label">REPRESENTATIVE SYNTHETIC IMAGERY</span>
            </div>
            <div class="hotel-mid">
              <div class="row-actions" style="gap:0.4rem;margin-bottom:0.25rem;">
                <span class="badge badge-info">${esc(m.destination)}, ${esc(m.country)}</span>
                <span class="badge badge-neutral">${fmtDur(m.duration_minutes)}</span>
                <span class="badge badge-warning">${esc((m.access_type || "standard").replace(/_/g, " "))}</span>
              </div>
              <h3 style="margin:0.2rem 0 0.35rem;">${esc(item.title)}</h3>
              <p class="muted" style="font-size:0.82rem;margin:0 0 0.55rem;">${esc(m.overview || "")}</p>
              <div class="badge-row">
                <span class="badge ${m.transfer_included ? "badge-success" : "badge-neutral"}">${m.transfer_included ? `Transfer: ${esc(m.transfer_type)}` : "No Transfer"}</span>
                <span class="badge ${m.meal_included ? "badge-success" : "badge-neutral"}">${m.meal_included ? `Meals: ${esc(m.meal_type)}` : "No Meals"}</span>
                <span class="badge ${m.guided ? "badge-info" : "badge-neutral"}">${m.guided ? `Guided (${esc(m.guide_language)})` : "Self-Guided"}</span>
                <span class="badge ${m.refundable ? "badge-success" : "badge-crimson"}">${m.refundable ? `Free Cancel (${m.cancel_deadline_hrs}h)` : "Non-Refundable"}</span>
                ${m.verified_rating ? `<span class="badge badge-warning">★ ${m.verified_rating}/5 (${m.review_count})</span>` : `<span class="badge badge-neutral">Unrated (Renormalized)</span>`}
              </div>
              <p class="muted" style="font-size:0.76rem;margin:0.45rem 0 0;"><strong>Why recommended?</strong> ${esc(why)}</p>
            </div>
            <div class="hotel-price-col">
              <span class="badge badge-info">COMPARED ${m.supplier_offers_compared || 1} SUPPLIER OFFERS</span>
              <div class="price-main mono-num">${fmtINR(m.total_payable_inr)}</div>
              <span class="muted" style="font-size:0.75rem;">Total for ${m.adults}A${m.children ? ` + ${m.children}C` : ""} · Tax-inclusive</span>
              <span class="muted" style="font-size:0.72rem;">Listing Score: <strong>${(item.listing_score * 100).toFixed(1)}</strong>/100</span>
              <div class="row-actions" style="flex-direction:column;width:100%;margin-top:0.5rem;">
                <button type="button" class="btn btn-primary btn-sm btn-ss-detail" data-att="${esc(m.attraction_id)}" style="width:100%;">View Details &amp; Reserve</button>
                <button type="button" class="btn btn-ghost btn-sm btn-ss-compare" data-att="${esc(m.attraction_id)}" style="width:100%;">Compare Supplier Offers</button>
              </div>
            </div>
          </article>
        `;
      })
      .join("");

    list.querySelectorAll(".btn-ss-detail").forEach((btn) => {
      btn.addEventListener("click", () => openSightseeingDetail(btn.dataset.att));
    });
    list.querySelectorAll(".btn-ss-compare").forEach((btn) => {
      btn.addEventListener("click", () => {
        onNavigate("compare");
        loadSameProductComparison("sightseeing", btn.dataset.att);
      });
    });
  }

  async function openSightseeingDetail(attractionId) {
    const modal = document.getElementById("hotel-detail-modal");
    const title = document.getElementById("hotel-detail-title");
    const body = document.getElementById("hotel-detail-body");
    if (!modal || !body) return;

    const adults = document.getElementById("ss-adults")?.value || "2";
    const children = document.getElementById("ss-children")?.value || "0";
    const actDate = document.getElementById("ss-date")?.value || "2027-02-15";

    title.textContent = "Loading Experience Details...";
    body.innerHTML = `<p class="muted">Fetching multi-supplier offers and inclusions...</p>`;
    modal.hidden = false;

    const res = await api.sightseeingDetail(attractionId, { adults, children });
    if (!res.ok) {
      body.innerHTML = `<p class="muted">Unable to load attraction details.</p>`;
      return;
    }

    const { attraction: att, offers, match_groups: groups, reviews } = res.data;
    title.textContent = `${att.name} (${att.destination})`;

    const firstOffer = offers[0] || {};
    const inc = firstOffer.inclusions || { included: [], excluded: [] };
    const itin = (att.itinerary || []).map((s, i) => `<li><strong>Step ${i + 1}:</strong> ${esc(s)}</li>`).join("");

    body.innerHTML = `
      <div class="row-actions" style="margin-bottom:0.75rem;">
        <span class="badge badge-warning">SYNTHETIC SUPPLIER OFFER</span>
        <span class="badge badge-info">${esc(att.category.replace(/_/g, " "))}</span>
        <span class="badge badge-success">${groups.length} Consolidated Variants from ${offers.length} Supplier Offers</span>
      </div>
      <p style="margin-top:0;">${esc(att.overview)}</p>
      <div class="ops-two-col" style="margin-bottom:0.9rem;">
        <div class="elevated-box">
          <h4>Itinerary &amp; Pickup Details</h4>
          <ul class="terms-list">${itin}</ul>
          <p class="muted" style="font-size:0.78rem;margin:0.4rem 0 0;"><strong>Pickup:</strong> ${esc(att.pickup_details)}</p>
          <p class="muted" style="font-size:0.78rem;margin:0.25rem 0 0;"><strong>Eligibility:</strong> ${esc(att.eligibility_restrictions)}</p>
        </div>
        <div class="elevated-box">
          <h4>Included vs. Excluded (Standard Entry)</h4>
          <p style="font-size:0.8rem;color:var(--success);margin:0.2rem 0;"><strong>Included:</strong></p>
          <ul class="terms-list">${(inc.included || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
          <p style="font-size:0.8rem;color:var(--crimson);margin:0.45rem 0 0.2rem;"><strong>Excluded:</strong></p>
          <ul class="terms-list">${(inc.excluded || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
        </div>
      </div>

      <h4>Same-Attraction Multi-Supplier Offers (${adults}A${Number(children) ? `, ${children}C` : ""} · ${esc(actDate)})</h4>
      <div class="table-wrap" style="margin-bottom:0.9rem;">
        <table class="data-table">
          <thead>
            <tr>
              <th>Offer Ref</th><th>Experience Option</th><th>Duration</th><th>Transfer / Meal</th><th>Cancellation &amp; Payment</th><th>Reliability</th><th>Total Payable</th><th>Action</th>
            </tr>
          </thead>
          <tbody>
            ${offers
              .map(
                (o) => `
              <tr>
                <td><strong>${esc(o.offer_reference)}</strong></td>
                <td>${esc(o.supplier_title)}<div class="badge-row" style="margin-top:0.25rem;">${(o.badges || []).map((b) => `<span class="badge badge-info">${esc(b)}</span>`).join("")}</div></td>
                <td>${fmtDur(o.duration_minutes)}</td>
                <td>${o.transfer_included ? esc(o.transfer_type) : "No Transfer"} / ${o.meal_included ? esc(o.meal_type) : "No Meal"}</td>
                <td>${o.refundable ? `Free ${o.cancel_deadline_hrs}h` : "Non-Ref"} · ${esc(o.payment_terms)}</td>
                <td>${o.supplier_reliability_pct}%</td>
                <td class="mono-num"><strong>${fmtINR(o.total_inr)}</strong></td>
                <td><button type="button" class="btn btn-primary btn-sm btn-book-ss-offer" data-offer="${esc(o.offer_id)}" data-title="${esc(o.supplier_title)}">Reserve</button></td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
      <div id="ss-booking-result" class="feedback-banner" hidden></div>
      ${
        reviews.length
          ? `<div class="elevated-box" style="margin-top:0.75rem;"><h4>Verified Synthetic Reviews (${reviews.length})</h4>${reviews.map((r) => `<p style="font-size:0.8rem;margin:0.3rem 0;"><strong>★ ${r.rating}/5</strong> — ${esc(r.comment)}</p>`).join("")}</div>`
          : ""
      }
    `;

    body.querySelectorAll(".btn-book-ss-offer").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!currentUser) {
          onToast("Please sign in to confirm a synthetic experience booking.", "warn");
          onRequireAuth();
          return;
        }
        const fb = document.getElementById("ss-booking-result");
        const idemKey = `ss-idem-${btn.dataset.offer}-${actDate}-${adults}-${children}`;
        const r = await api.bookSightseeing({
          offer_id: btn.dataset.offer,
          activity_date: actDate,
          time_slot: "09:30",
          adults: Number(adults),
          children: Number(children),
          guest_name: currentUser.full_name || "Guest Traveler",
          guest_email: currentUser.email || "",
          idempotency_key: idemKey,
        });
        fb.hidden = false;
        if (r.ok) {
          const bk = r.data.booking;
          fb.className = "feedback-banner ok";
          fb.textContent = `${r.data.message} Ref: ${bk.booking_ref} · Total: ${fmtINR(bk.total_minor / 100)} · Idempotency: ${bk.idempotency_key}`;
          onToast(`Experience ${bk.booking_ref} confirmed!`, "ok");
        } else {
          fb.className = "feedback-banner err";
          fb.textContent = r.data?.detail || "Unable to reserve experience.";
        }
      });
    });
  }

  // ============================================================
  // SAME-PRODUCT SUPPLIER COMPARISON (#view-compare)
  // ============================================================
  async function loadSameProductComparison(mode = null, targetId = null) {
    const modeSel = document.getElementById("cmp-product-type");
    const itemSel = document.getElementById("cmp-product-select");
    const host = document.getElementById("cmp-results-host");
    if (!modeSel || !itemSel || !host) return;

    if (mode) modeSel.value = mode;
    const activeMode = modeSel.value;

    // Populate dropdown if switching mode or empty
    if (itemSel.dataset.loadedMode !== activeMode || itemSel.options.length === 0) {
      if (activeMode === "hotel") {
        itemSel.innerHTML = [
          ["HTL_BEN_001", "Grand Bengaluru Residency (Bengaluru · 4★)"],
          ["HTL_BEN_002", "Azure Bengaluru Regency (Bengaluru · 5★)"],
          ["HTL_HYD_001", "Grand Hyderabad Residency (Hyderabad · 4★)"],
          ["HTL_GOA_001", "Grand Goa Residency (Goa · 4★)"],
          ["HTL_DUB_001", "Grand Dubai Residency (Dubai · 5★)"],
          ["HTL_SIN_001", "Grand Singapore Residency (Singapore · 5★)"],
        ]
          .map(([v, l]) => `<option value="${v}">${l}</option>`)
          .join("");
      } else {
        const res = await api.searchSightseeing({ destination: "all" });
        const exps = res.ok ? res.data.experiences || [] : [];
        itemSel.innerHTML = exps
          .slice(0, 15)
          .map((e) => `<option value="${esc(e.product_id)}">${esc(e.title)} (${esc(e.metadata?.destination)})</option>`)
          .join("");
      }
      itemSel.dataset.loadedMode = activeMode;
    }

    if (targetId) {
      itemSel.value = targetId;
    }
    const chosenId = itemSel.value;
    if (!chosenId) return;

    host.innerHTML = `<div class="card"><p class="muted">Comparing live supplier offers for selected product...</p></div>`;

    if (activeMode === "hotel") {
      const res = await api.compareSameHotel(chosenId, { nights: 2, adults: 2 });
      if (!res.ok) {
        host.innerHTML = `<div class="card"><p class="muted">Could not load hotel supplier offers.</p></div>`;
        return;
      }
      const { hotel, offers, internal_costs_visible: showCost, commercial_separation_explanations: exps } = res.data;
      host.innerHTML = `
        <div class="card panel">
          <div class="panel-header">
            <div>
              <span class="badge badge-warning">SAME-PRODUCT SUPPLIER COMPARISON · SYNTHETIC</span>
              <h3 style="margin-top:0.35rem;">${esc(hotel.hotel_name)} (${esc(hotel.city_name)} · ${hotel.star_rating}★)</h3>
              <p class="muted">Commercially incompatible room policies (meal plan, refundability, payment terms) are kept strictly separate. ${showCost ? "Internal supplier costs visible (Admin/Exec role)." : "Supplier references anonymized for Guest/Agent privacy."}</p>
            </div>
          </div>
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Offer Ref</th><th>Room Type &amp; Commercial Group</th><th>Total Payable</th><th>Availability</th><th>Inclusions</th><th>Cancellation</th><th>Payment Terms</th><th>Reliability</th>${showCost ? "<th>Net Margin</th>" : ""}<th>Recommendation &amp; Evidence Badges</th>
                </tr>
              </thead>
              <tbody>
                ${offers
                  .map(
                    (o) => `
                  <tr>
                    <td><strong>${esc(o.offer_reference)}</strong></td>
                    <td><strong>${esc(o.room_type)}</strong><br/><small class="muted">${esc(o.commercial_group)}</small></td>
                    <td class="mono-num"><strong>${fmtINR(o.total_payable_inr)}</strong></td>
                    <td>${esc(o.availability)}</td>
                    <td>${esc(o.inclusions)}</td>
                    <td>${esc(o.cancellation_policy)}</td>
                    <td>${esc(o.payment_terms)}</td>
                    <td>${o.supplier_reliability_pct}%</td>
                    ${showCost ? `<td class="mono-num">₹${o.internal_margin_inr}</td>` : ""}
                    <td>
                      <div class="badge-row" style="margin-bottom:0.25rem;">${(o.badges || []).map((b) => `<span class="badge badge-success">${esc(b)}</span>`).join("")}</div>
                      <small class="muted">${esc(o.recommendation_reason)}</small>
                    </td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
          <div class="elevated-box" style="margin-top:0.85rem;">
            <h4>Commercial Equivalence Verification Explanations (vs. Offer #1)</h4>
            <ul class="terms-list">
              ${exps.map((e) => `<li><strong>${esc(e.room_b)}</strong> &rarr; <span class="badge ${e.decision === "EQUIVALENT" ? "badge-success" : "badge-warning"}">${esc(e.decision)}</span> ${esc(e.explanation)}</li>`).join("")}
            </ul>
          </div>
        </div>
      `;
    } else {
      const res = await api.sightseeingDetail(chosenId, { adults: 2, children: 0 });
      if (!res.ok) {
        host.innerHTML = `<div class="card"><p class="muted">Could not load sightseeing supplier offers.</p></div>`;
        return;
      }
      const { attraction: att, offers, pair_decisions: pdecs } = res.data;
      host.innerHTML = `
        <div class="card panel">
          <div class="panel-header">
            <div>
              <span class="badge badge-warning">SAME-ATTRACTION SUPPLIER COMPARISON · SYNTHETIC</span>
              <h3 style="margin-top:0.35rem;">${esc(att.name)} (${esc(att.destination)})</h3>
              <p class="muted">Separates standard vs. skip-the-line/premium access, transfer inclusions, meal options, duration, and refundability.</p>
            </div>
          </div>
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr><th>Offer Ref</th><th>Activity Option</th><th>Total Payable</th><th>Duration</th><th>Transfer &amp; Meal</th><th>Cancellation</th><th>Payment Terms</th><th>Reliability</th><th>Evidence Badges</th></tr>
              </thead>
              <tbody>
                ${offers
                  .map(
                    (o) => `
                  <tr>
                    <td><strong>${esc(o.offer_reference)}</strong></td>
                    <td>${esc(o.supplier_title)}</td>
                    <td class="mono-num"><strong>${fmtINR(o.total_inr)}</strong></td>
                    <td>${fmtDur(o.duration_minutes)}</td>
                    <td>${o.transfer_included ? esc(o.transfer_type) : "None"} / ${o.meal_included ? esc(o.meal_type) : "None"}</td>
                    <td>${o.refundable ? `Free ${o.cancel_deadline_hrs}h` : "Non-Refundable"}</td>
                    <td>${esc(o.payment_terms)}</td>
                    <td>${o.supplier_reliability_pct}%</td>
                    <td><div class="badge-row">${(o.badges || []).map((b) => `<span class="badge badge-info">${esc(b)}</span>`).join("")}</div></td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
          <div class="elevated-box" style="margin-top:0.85rem;">
            <h4>Stage A / Stage B Equivalence Decisions</h4>
            <ul class="terms-list">
              ${(pdecs || []).slice(0, 6).map((d) => `<li><code>${esc(d.offer_a_id)}</code> vs <code>${esc(d.offer_b_id)}</code> &rarr; <span class="badge ${d.decision === "MATCHED" ? "badge-success" : "badge-warning"}">${esc(d.decision)}</span> ${esc(d.explanation)}</li>`).join("")}
            </ul>
          </div>
        </div>
      `;
    }
  }

  function init() {
    document.getElementById("ss-search-form")?.addEventListener("submit", (e) => {
      e.preventDefault();
      searchSightseeing();
    });
    document.getElementById("btn-ss-clear")?.addEventListener("click", () => {
      ["ss-dest", "ss-category", "ss-duration", "ss-transfer", "ss-meals", "ss-lang", "ss-access", "ss-refundable"].forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.value = "all";
      });
      ["ss-min-budget", "ss-max-budget"].forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.value = "";
      });
      searchSightseeing();
    });
    document.getElementById("cmp-product-type")?.addEventListener("change", () => loadSameProductComparison());
    document.getElementById("cmp-product-select")?.addEventListener("change", () => loadSameProductComparison());
    document.getElementById("btn-cmp-refresh")?.addEventListener("click", () => loadSameProductComparison());
  }

  async function onShowSightseeing() {
    if (!initialized) {
      initialized = true;
      await searchSightseeing();
    }
  }

  return { init, setUser, searchSightseeing, onShowSightseeing, openSightseeingDetail, loadSameProductComparison };
}
