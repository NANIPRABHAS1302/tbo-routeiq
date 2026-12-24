/**
 * Normal / Travel Agent Portal (b2c) module.
 * Handles dynamic city loading, search, filters, 16->Top-K animated routing strip,
 * 3-column hotel cards, Compare drawer (up to 3 hotels, no internal margins),
 * Save bookmarks, Why-this-offer panel, and per-offer Terms & Conditions modal.
 */

import { api } from "./api-client.js";
import { createDateRangePicker } from "./date-range-picker.js";
import { createOccupancyPicker } from "./occupancy-picker.js";

const MEAL_LABELS = {
  RO: "Room Only",
  BB: "Breakfast Included",
  HB: "Half Board",
  FB: "Full Board",
  AI: "All Inclusive",
};

const STRATEGY_LABELS = {
  lgbm_epsilon_greedy: "RouteIQ Adaptive Router",
  static_top_k: "Static Top-K Router",
  random_k: "Random-K Baseline",
  all_suppliers: "Full 16-Supplier Fan-Out",
};

const HOTEL_VISUALS = [
  { src: "/static/img/hotel-exterior.svg", label: "Exterior" },
  { src: "/static/img/hotel-room.svg", label: "Suite Room" },
  { src: "/static/img/hotel-spa.svg", label: "Dining & Spa" },
];

function fmtINR(v) {
  return "₹" + Number(v || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 });
}

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function createAgentController({ onSelectCheckout, onViewDetail, onToast }) {
  const state = {
    lastResponse: null,
    allHotels: [],
    catalogHotels: [],
    compareMap: new Map(),
    savedSet: new Set(),
    skipAnimation: false,
    animTimer: null,
    leafletMap: null,
    leafletMarkers: [],
  };

  function showSkeletons() {
    const list = document.getElementById("agent-hotel-list");
    list.innerHTML = Array.from({ length: 4 })
      .map(() => `<div class="skeleton-card" aria-hidden="true"></div>`)
      .join("");
  }

  function populateMandalOptions(stateVal = "all", cityVal = "all") {
    const mandalSel = document.getElementById("filter-mandal");
    if (!mandalSel) return;
    const prev = mandalSel.value || "all";
    const matching = state.catalogHotels.filter((h) => {
      if (stateVal !== "all" && h.state !== stateVal) return false;
      if (cityVal !== "all" && h.city_name !== cityVal) return false;
      return true;
    });
    const mandals = Array.from(
      new Set(matching.map((h) => h.mandal_locality).filter(Boolean))
    ).sort();
    mandalSel.innerHTML =
      `<option value="all">All Localities (${mandals.length})</option>` +
      mandals.map((m) => `<option value="${esc(m)}">${esc(m)}</option>`).join("");
    if (mandals.includes(prev)) {
      mandalSel.value = prev;
    }
  }

  async function initDestinations() {
    const citySel = document.getElementById("agent-city");
    const stateSel = document.getElementById("filter-state");
    const res = await api.getHotels();
    state.catalogHotels = res.ok && Array.isArray(res.data?.hotels) ? res.data.hotels : [];
    const cities =
      res.ok && Array.isArray(res.data?.cities) && res.data.cities.length > 0
        ? res.data.cities
        : ["Anantapur", "Bengaluru", "Dubai", "Goa", "Hyderabad", "Mumbai", "Mysuru", "Pune", "Singapore", "Tirupati", "Warangal"];
    const states =
      res.ok && Array.isArray(res.data?.states) && res.data.states.length > 0
        ? res.data.states
        : ["Andhra Pradesh", "Dubai (UAE)", "Goa", "Karnataka", "Maharashtra", "Singapore", "Telangana"];

    citySel.innerHTML =
      `<option value="All">All Destinations (${state.catalogHotels.length || 70})</option>` +
      cities.map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
    citySel.value = "Bengaluru";

    if (stateSel) {
      stateSel.innerHTML =
        `<option value="all">All States</option>` +
        states.map((s) => `<option value="${esc(s)}">${esc(s)}</option>`).join("");
    }
    populateMandalOptions("all", citySel.value);
  }

  function renderRoutingStrip(routing, dedup) {
    const grid = document.getElementById("supplier-node-grid");
    const meta = document.getElementById("routing-trace-meta");
    if (state.animTimer) {
      clearTimeout(state.animTimer);
      state.animTimer = null;
    }

    const selected = new Set(routing?.selected_suppliers || []);
    const throttled = new Set(routing?.throttled_suppliers || []);
    const circuitOpen = new Set(routing?.circuit_open_suppliers || []);
    const reasons = routing?.reason_codes || {};

    const nodes = [];
    grid.innerHTML = "";
    for (let i = 1; i <= 16; i += 1) {
      const sid = `SUP_${String(i).padStart(2, "0")}`;
      const el = document.createElement("div");
      el.className = "sup-node";
      el.dataset.sid = sid;
      el.innerHTML = `${sid}<small>WAIT</small>`;
      grid.appendChild(el);
      nodes.push({ sid, el });
    }

    const applyNodeState = ({ sid, el }) => {
      el.className = "sup-node";
      let label = "SKIPPED";
      if (selected.has(sid)) {
        el.classList.add("state-selected");
        const r = reasons[sid] || [];
        label = r.includes("EPSILON_EXPLORE")
          ? "EXPLORE"
          : r.includes("CONTRACT_MIN_EXPOSURE_FLOOR")
          ? "FLOOR"
          : "SELECTED";
      } else if (circuitOpen.has(sid)) {
        el.classList.add("state-circuit");
        label = "CIRCUIT";
      } else if (throttled.has(sid)) {
        el.classList.add("state-limited");
        label = "RPM LTD";
      }
      el.innerHTML = `${sid}<small>${label}</small>`;
    };

    const incompat = dedup?.incompatible_merge_count ?? 0;
    const merged = dedup?.true_duplicate_count ?? 0;
    const friendlyStrategy =
      STRATEGY_LABELS[routing?.strategy] || "RouteIQ Adaptive Router";
    meta.textContent = `Evaluated ${selected.size} of 16 suppliers · ${incompat} Incompatible Merges · ${merged} True Duplicates Merged · Engine: ${friendlyStrategy}`;

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (state.skipAnimation || reducedMotion) {
      nodes.forEach(applyNodeState);
      return;
    }

    let idx = 0;
    const step = () => {
      if (idx >= nodes.length) return;
      applyNodeState(nodes[idx]);
      idx += 1;
      state.animTimer = setTimeout(step, 35);
    };
    step();
  }

  function getFilteredHotels() {
    const stateFilter = document.getElementById("filter-state")?.value || "all";
    const mandalFilter = document.getElementById("filter-mandal")?.value || "all";
    const maxBudget = document.getElementById("filter-budget").value;
    const starsVal = document.getElementById("filter-stars").value;
    const meal = document.getElementById("filter-meal").value;
    const acFilter = document.getElementById("filter-ac")?.value || "all";
    const bedFilter = document.getElementById("filter-bed")?.value || "all";
    const payFilter = document.getElementById("filter-payment")?.value || "all";
    const needSpa = document.getElementById("filter-spa").checked;
    const needPool = document.getElementById("filter-pool").checked;
    const needRef = document.getElementById("filter-refundable").checked;
    const needVeg = document.getElementById("filter-veg")?.checked || false;
    const needNonVeg = document.getElementById("filter-nonveg")?.checked || false;
    const needAcc = document.getElementById("filter-accessible")?.checked || false;

    return state.allHotels.filter((h) => {
      if (stateFilter !== "all" && h.state !== stateFilter) return false;
      if (mandalFilter !== "all" && h.mandal_locality !== mandalFilter) return false;
      if (maxBudget !== "all" && h.total_price > Number(maxBudget)) return false;
      if (starsVal === "4plus" && h.star_rating < 4) return false;
      if (starsVal !== "0" && starsVal !== "4plus" && h.star_rating !== Number(starsVal)) return false;
      if (meal === "breakfast" && h.meal_plan === "RO") return false;
      if (meal !== "all" && meal !== "breakfast" && h.meal_plan !== meal) return false;
      if (acFilter !== "all" && !(h.supported_ac_types || []).includes(acFilter)) return false;
      if (bedFilter !== "all" && h.best_offer?.bed_type !== bedFilter) return false;
      if (payFilter !== "all" && (h.best_offer?.payment_terms || "pay_now") !== payFilter) return false;
      if (needSpa && !h.facilities?.spa) return false;
      if (needPool && !h.facilities?.pool) return false;
      if (needRef && !h.refundable) return false;
      if (needVeg && !(h.dietary_types || []).includes("vegetarian")) return false;
      if (needNonVeg && !(h.dietary_types || []).includes("non_vegetarian")) return false;
      if (needAcc && !h.best_offer?.accessible) return false;
      return true;
    });
  }

  function openMapModal() {
    const modal = document.getElementById("map-modal");
    const canvas = document.getElementById("hotel-map-canvas");
    const fallback = document.getElementById("hotel-map-fallback");
    const hotels = getFilteredHotels();
    modal.hidden = false;

    if (typeof window.L === "undefined") {
      canvas.hidden = true;
      fallback.hidden = false;
      fallback.innerHTML = hotels.length
        ? hotels
            .map(
              (h) => `
          <div class="elevated-box">
            <strong>${esc(h.hotel_name)} (${h.star_rating}★)</strong>
            <p class="muted">${esc(h.mandal_locality || h.city_name)}, ${esc(h.state || h.city_name)}</p>
            <p style="font-family:var(--font-mono);font-size:0.76rem;margin:0.3rem 0;">Lat ${h.lat}, Lon ${h.lon}</p>
            <strong style="font-family:var(--font-mono);">${fmtINR(h.total_price)}</strong>
          </div>
        `
            )
            .join("")
        : `<p class="muted">No filtered hotels to plot.</p>`;
      return;
    }

    canvas.hidden = false;
    fallback.hidden = true;

    if (!state.leafletMap) {
      state.leafletMap = window.L.map("hotel-map-canvas").setView([15.5, 77.5], 6);
      const tileLayer = window.L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 18,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors',
      }).addTo(state.leafletMap);
      let tileErrs = 0;
      tileLayer.on("tileerror", () => {
        tileErrs += 1;
        if (tileErrs >= 4) {
          canvas.hidden = true;
          fallback.hidden = false;
          fallback.innerHTML = hotels
            .slice(0, 30)
            .map(
              (h) => `
            <div class="elevated-box">
              <strong>${esc(h.hotel_name)} (${h.star_rating}★)</strong>
              <p class="muted">${esc(h.mandal_locality || h.city_name)}, ${esc(h.state || h.city_name)}</p>
              <p style="font-family:var(--font-mono);font-size:0.76rem;margin:0.3rem 0;">Lat ${h.lat}, Lon ${h.lon}</p>
              <strong style="font-family:var(--font-mono);">${fmtINR(h.total_price)}</strong>
            </div>`
            )
            .join("");
        }
      });
    }

    state.leafletMarkers.forEach((m) => m.remove());
    state.leafletMarkers = [];

    const bounds = [];
    hotels.forEach((h) => {
      if (typeof h.lat === "number" && typeof h.lon === "number") {
        const marker = window.L.marker([h.lat, h.lon]).addTo(state.leafletMap);
        marker.bindPopup(
          `<strong>${esc(h.hotel_name)} (${h.star_rating}★)</strong><br/>${esc(
            h.mandal_locality || h.city_name
          )}, ${esc(h.state || h.city_name)}<br/><strong>${fmtINR(h.total_price)}</strong> (${esc(
            h.meal_plan
          )})`
        );
        state.leafletMarkers.push(marker);
        bounds.push([h.lat, h.lon]);
      }
    });

    setTimeout(() => {
      state.leafletMap.invalidateSize();
      if (bounds.length > 0) {
        state.leafletMap.fitBounds(bounds, { padding: [32, 32], maxZoom: 13 });
      }
    }, 60);
  }

  function updateSavedAndCompareUI() {
    document.getElementById("agent-saved-count").textContent =
      `${state.savedSet.size} saved · ${state.compareMap.size} comparing`;
    document.getElementById("compare-count").textContent = String(state.compareMap.size);
    document.getElementById("btn-open-compare").disabled = state.compareMap.size === 0;
  }

  function openTermsModal(hotel = null) {
    const modal = document.getElementById("terms-modal");
    const body = document.getElementById("terms-modal-body");
    if (hotel) {
      const cancelDesc = hotel.refundable
        ? `Free cancellation until ${hotel.cancel_deadline_hrs} hours prior to check-in (${hotel.best_offer.check_in}).`
        : "Strictly Non-Refundable — 100% cancellation charge applies upon confirmation.";
      body.innerHTML = `
        <p class="muted" style="margin-bottom:0.75rem;"><strong>Prototype Policy for:</strong> ${esc(hotel.hotel_name)} — ${esc(hotel.room_name)} (${esc(hotel.meal_plan)})</p>
        <ul class="terms-list">
          <li><strong>Cancellation Deadline:</strong> ${cancelDesc}</li>
          <li><strong>Refundability Lock:</strong> Hard commercial attribute lock ensures refundable and non-refundable offers are never cross-merged.</li>
          <li><strong>Tax &amp; Currency Transparency:</strong> Displayed total of <strong>${fmtINR(hotel.total_price)}</strong> (${esc(hotel.currency)}) is tax-inclusive for ${hotel.nights} night(s), ${hotel.rooms} room(s).</li>
          <li><strong>Price-Change Revalidation Consent:</strong> Supplier rates are revalidated live at checkout; any <code>price_delta</code> pauses booking until explicit agent consent.</li>
          <li><strong>Idempotency &amp; Timeout Safety:</strong> Stable <code>idempotency_key</code> prevents double bookings; ambiguous timeouts return <code>AMBIGUOUS_CHECK</code>.</li>
        </ul>
      `;
    } else {
      body.innerHTML = `
        <p class="muted" style="margin-bottom:0.75rem;"><strong>TBO RouteIQ Prototype Policy (SYNTHETIC PROTOTYPE):</strong></p>
        <ul class="terms-list">
          <li><strong>14-Field Hard Compatibility Lock:</strong> Offers must match hotel, dates, occupancy, meal plan, refundability, cancellation deadline, bed type, view, smoking, accessibility, currency, and tax-inclusivity before clustering.</li>
          <li><strong>Live Revalidation Guarantee:</strong> Cached backup offers are never auto-confirmed; every booking or 1-hop failover revalidates live price and availability.</li>
          <li><strong>Price-Delta Consent &amp; Idempotency:</strong> Price jumps require explicit agent confirmation, and every checkout uses a deterministic <code>idempotency_key</code> + <code>correlation_id</code>.</li>
        </ul>
      `;
    }
    modal.hidden = false;
  }

  function renderCompareDrawer() {
    const body = document.getElementById("compare-body");
    const items = Array.from(state.compareMap.values());
    if (items.length === 0) {
      body.innerHTML = `<p class="muted">Select up to 3 hotels to compare side by side.</p>`;
      return;
    }
    // Strictly zero internal supplier margins exposed in comparison view
    body.innerHTML = `
      <div class="compare-grid">
        ${items
          .map(
            (h) => `
          <div class="elevated-box">
            <span class="badge badge-warning" aria-label="${h.star_rating} out of 5 stars">${h.star_rating}★</span>
            <h4 style="margin-top:0.5rem;">${esc(h.hotel_name)}</h4>
            <p class="muted">${esc(h.city_name)} · ${esc(h.room_name)}</p>
            <div class="kv-list" style="margin-top:0.6rem;">
              <div><span>Total (Tax-Incl.)</span><strong>${fmtINR(h.total_price)}</strong></div>
              <div><span>Per Night</span><span>${fmtINR(h.per_night_price)}</span></div>
              <div><span>Meal Plan</span><span>${esc(MEAL_LABELS[h.meal_plan] || h.meal_plan)}</span></div>
              <div><span>Cancellation</span><span>${h.refundable ? `Free (${h.cancel_deadline_hrs}h)` : "Non-Ref"}</span></div>
              <div><span>Amenities</span><span>${[h.facilities?.food ? "Dining Available" : null, h.facilities?.spa ? "Spa" : null, h.facilities?.pool ? "Pool" : null].filter(Boolean).join(", ") || "Standard"}</span></div>
              <div><span>Suppliers Checked</span><span>${h.compared_suppliers_count} of ${h.total_suppliers}</span></div>
              <div><span>Estimated Booking Success</span><span>${h.reliability_pct}%</span></div>
            </div>
            <button type="button" class="btn btn-primary btn-sm btn-compare-book" data-code="${esc(h.hotel_code)}" style="width:100%;">Select Room</button>
          </div>
        `
          )
          .join("")}
      </div>
    `;
    body.querySelectorAll(".btn-compare-book").forEach((btn) => {
      btn.addEventListener("click", () => {
        const h = state.compareMap.get(btn.dataset.code);
        closeCompareDrawer();
        if (h) onSelectCheckout(h);
      });
    });
  }

  function openCompareDrawer() {
    renderCompareDrawer();
    document.getElementById("compare-backdrop").hidden = false;
    const dr = document.getElementById("compare-drawer");
    dr.setAttribute("aria-hidden", "false");
    requestAnimationFrame(() => dr.classList.add("open"));
  }

  function closeCompareDrawer() {
    const dr = document.getElementById("compare-drawer");
    dr.classList.remove("open");
    dr.setAttribute("aria-hidden", "true");
    document.getElementById("compare-backdrop").hidden = true;
  }

  function renderHotelList() {
    const list = document.getElementById("agent-hotel-list");
    const heading = document.getElementById("agent-results-heading");
    const filtered = getFilteredHotels();
    const city = document.getElementById("agent-city").value || "All Cities";
    const nights = state.lastResponse?.nights || 2;

    heading.textContent = `${filtered.length} Hotels in ${city} (${nights} nights)`;
    if (filtered.length === 0) {
      list.innerHTML = `<div class="card panel"><p class="muted">No hotels match the current filters. Try clearing filters.</p></div>`;
      return;
    }

    list.innerHTML = "";
    filtered.forEach((h, cardIdx) => {
      const card = document.createElement("article");
      card.className = "card hotel-card";
      const isSaved = state.savedSet.has(h.hotel_code);
      const isComparing = state.compareMap.has(h.hotel_code);
      const visual = HOTEL_VISUALS[(cardIdx + h.star_rating) % HOTEL_VISUALS.length];

      const attractionsHtml = (h.nearby_attractions || [])
        .map((a) => `<span class="chip">${esc(a.name)} · ${a.distance_km} km</span>`)
        .join("");

      const mealLabel = MEAL_LABELS[h.meal_plan] || h.meal_plan;
      const whyItems = (h.why_this_offer || []).map((r) => `<li>${esc(r)}</li>`).join("");

      card.innerHTML = `
        <div class="hotel-visual" data-city="${esc(h.city_name)}">
          <img class="hotel-photo" src="${visual.src}" alt="${esc(h.hotel_name)} — ${visual.label} (Representative Synthetic Imagery)" loading="lazy" />
          <div class="visual-overlay">
            <span class="star-badge" aria-label="${h.star_rating} out of 5 stars">${h.star_rating}★</span>
            <div class="visual-bottom">
              <div class="visual-meta">
                <span>${visual.label}</span>
                <span>${esc(h.city_name)}</span>
              </div>
              <span class="synthetic-img-tag">Representative Synthetic Imagery</span>
            </div>
          </div>
        </div>

        <div class="hotel-center">
          <div>
            <h4>${esc(h.hotel_name)}</h4>
            <p class="muted">${esc(h.address)} · <strong>${esc(h.room_name)}</strong></p>
            <div class="chips-row" style="margin-top:0.28rem;">
              ${h.state ? `<span class="chip">${esc(h.state)}</span>` : ""}
              ${h.mandal_locality ? `<span class="chip">${esc(h.mandal_locality)}</span>` : ""}
            </div>
          </div>
          <div class="chips-row">${attractionsHtml}</div>
          <div class="chips-row">
            <span class="badge badge-warning">${esc(mealLabel)}</span>
            ${h.facilities?.food ? `<span class="badge badge-neutral">Dining Available</span>` : ""}
            ${h.facilities?.spa ? `<span class="badge badge-neutral">Spa</span>` : ""}
            ${h.facilities?.pool ? `<span class="badge badge-neutral">Pool</span>` : ""}
            ${
              h.refundable
                ? `<span class="badge badge-success">Free Cancel · ${h.cancel_deadline_hrs}h</span>`
                : `<span class="badge badge-crimson">Non-Refundable</span>`
            }
          </div>
          <div class="row-actions">
            <button type="button" class="btn-link btn-view-hotel-detail">View Details &amp; Rooms</button>
            <button type="button" class="btn-link btn-why-toggle">Why this offer?</button>
            <button type="button" class="btn-link btn-offer-terms">Booking Policies</button>
          </div>
          <div class="why-panel" hidden>
            <strong>RouteIQ Offer Explanation</strong>
            <ul>${whyItems}</ul>
          </div>
        </div>

        <div class="hotel-right">
          <span class="badge badge-info">Compared across ${h.compared_suppliers_count} of ${h.total_suppliers} suppliers</span>
          <div>
            <div class="price-total">${fmtINR(h.total_price)}</div>
            <div class="price-sub">${fmtINR(h.per_night_price)} / night · Tax-inclusive</div>
            <div class="price-sub">Estimated Booking Success: ${h.reliability_pct}%</div>
          </div>
          <div class="card-cta-stack">
            <button type="button" class="btn btn-primary btn-select-room">Select Room</button>
            <div class="card-secondary-btns">
              <button type="button" class="btn btn-ghost btn-sm btn-compare-toggle">${isComparing ? "Comparing" : "Compare"}</button>
              <button type="button" class="btn btn-ghost btn-sm btn-save-toggle">${isSaved ? "Saved ★" : "Save"}</button>
            </div>
          </div>
        </div>
      `;

      card.querySelector(".btn-view-hotel-detail")?.addEventListener("click", () => {
        if (onViewDetail) onViewDetail(h.hotel_code);
      });
      card.querySelector(".btn-why-toggle").addEventListener("click", () => {
        const panel = card.querySelector(".why-panel");
        panel.hidden = !panel.hidden;
      });
      card.querySelector(".btn-offer-terms").addEventListener("click", () => openTermsModal(h));
      card.querySelector(".btn-select-room").addEventListener("click", () => onSelectCheckout(h));

      card.querySelector(".btn-save-toggle").addEventListener("click", async () => {
        if (state.savedSet.has(h.hotel_code)) {
          state.savedSet.delete(h.hotel_code);
          await api.guestRemoveSaved(h.hotel_code).catch(() => {});
        } else {
          state.savedSet.add(h.hotel_code);
          await api.guestSaveHotel(h.hotel_code).catch(() => {});
          onToast(`Saved ${h.hotel_name}`, "ok");
        }
        updateSavedAndCompareUI();
        renderHotelList();
      });

      card.querySelector(".btn-compare-toggle").addEventListener("click", () => {
        if (state.compareMap.has(h.hotel_code)) {
          state.compareMap.delete(h.hotel_code);
        } else {
          if (state.compareMap.size >= 3) {
            onToast("You can compare up to 3 hotels at a time.", "warn");
            return;
          }
          state.compareMap.set(h.hotel_code, h);
        }
        updateSavedAndCompareUI();
        renderHotelList();
      });

      list.appendChild(card);
    });
  }

  async function runSearch(e = null) {
    if (e) e.preventDefault();
    const btn = document.getElementById("btn-agent-search");
    btn.disabled = true;
    btn.textContent = "Routing...";
    showSkeletons();

    const cityVal = document.getElementById("agent-city").value || "Bengaluru";
    const stateVal = document.getElementById("filter-state")?.value || "all";
    const mandalVal = document.getElementById("filter-mandal")?.value || "all";
    const check_in = document.getElementById("agent-checkin").value;
    const check_out = document.getElementById("agent-checkout").value;
    const occState = state.occPicker
      ? state.occPicker.getState()
      : {
          adults: Number(document.getElementById("agent-adults").value || 2),
          children: Number(document.getElementById("agent-children").value || 0),
          rooms: Number(document.getElementById("agent-rooms").value || 1),
          childrenAges: [],
        };
    const adults = occState.adults;
    const rooms = occState.rooms;
    const children_ages =
      occState.childrenAges.length === occState.children
        ? occState.childrenAges
        : Array.from({ length: occState.children }, (_, i) => 6 + (i % 6));
    window.__routeiqChildrenAges = children_ages;
    const sort_by = document.getElementById("agent-sort").value;

    const res = await api.searchHotels({
      city: cityVal === "All" ? "all" : cityVal,
      state: stateVal === "all" ? null : stateVal,
      mandal_locality: mandalVal === "all" ? null : mandalVal,
      check_in,
      check_out,
      adults,
      children_ages,
      rooms,
      sort_by,
      seed: Math.floor(Date.now() % 10000),
    });

    const sourceMode = document.getElementById("agent-source-mode")?.value || "SYNTHETIC";
    const liveSlot = document.getElementById("tbo-live-results-slot");
    const synthList = document.getElementById("agent-hotel-list");

    if (sourceMode === "TBO_API" || sourceMode === "HYBRID_EVALUATION") {
      if (liveSlot) {
        liveSlot.hidden = false;
        liveSlot.innerHTML = `<div class="card"><p class="muted">Querying authorized TBO Hotel API (${esc(payload.city === "All" ? "Bengaluru" : payload.city)})...</p></div>`;
      }
      const liveRes = await api.tboLiveHotelSearch({
        destination: payload.city === "All" ? "Bengaluru" : payload.city,
        check_in: payload.check_in,
        check_out: payload.check_out,
        adults: payload.adults,
        children_ages: payload.children_ages,
        rooms_count: payload.rooms,
        sort_by: payload.sort_by,
        requested_mode: sourceMode,
      });
      renderTboLiveSlot(liveRes.ok ? liveRes.data : null, sourceMode);
      if (sourceMode === "TBO_API") {
        // NEVER silently substitute simulated inventory in TBO_API mode!
        if (synthList) synthList.innerHTML = "";
        btn.disabled = false;
        btn.textContent = "Search Hotels";
        return;
      }
    } else if (liveSlot) {
      liveSlot.hidden = true;
      liveSlot.innerHTML = "";
    }

    btn.disabled = false;
    btn.textContent = "Search Hotels";

    if (!res.ok) {
      onToast(`Search failed (${res.status})`, "warn");
      return;
    }

    state.lastResponse = res.data;
    state.allHotels = res.data.hotels || [];
    renderRoutingStrip(res.data.routing, res.data.dedup);
    renderHotelList();
  }

  function renderTboLiveSlot(data, sourceMode) {
    const slot = document.getElementById("tbo-live-results-slot");
    if (!slot) return;
    if (!data || !data.available) {
      slot.innerHTML = `
        <div class="card panel" style="border-left:3px solid var(--crimson);">
          <div class="row-actions" style="justify-content:space-between;">
            <span class="badge badge-crimson">${esc(data?.inventory_label || "TBO SANDBOX INVENTORY")} · UNAVAILABLE</span>
            <span class="badge badge-neutral">${esc(data?.status || "PROVIDER_UNAVAILABLE")}</span>
          </div>
          <p style="margin:0.5rem 0 0.25rem;"><strong>${esc(data?.message || "Official TBO Hotel API did not return inventory for this request.")}</strong></p>
          <p class="muted" style="font-size:0.78rem;margin:0;">In <code>TBO_API</code> mode, simulated inventory is never silently substituted. Switch Source to <code>SIMULATED SUPPLIER INVENTORY</code> or <code>HYBRID EVALUATION</code> to compare synthetic results.</p>
        </div>`;
      return;
    }

    const hotels = data.hotels || [];
    const headerBadge = sourceMode === "HYBRID_EVALUATION" ? "HYBRID EVALUATION · TBO SANDBOX INVENTORY" : data.inventory_label;
    slot.innerHTML = `
      <div class="card panel" style="border-top:2px solid var(--success);">
        <div class="panel-header">
          <div>
            <span class="badge badge-success">${esc(headerBadge)}</span>
            <h3 style="margin-top:0.35rem;">${data.hotel_count} Live TBO Hotels (${data.room_offer_count} Room Offers) · ${data.latency_ms ?? "—"} ms</h3>
            <p class="muted" style="font-size:0.76rem;margin:0.2rem 0 0;">${esc(data.unsupported_filters_note || "")} · Real booking execution disabled (read-only validation).</p>
          </div>
          <span class="badge badge-info">STATUS: ${esc(data.status)}</span>
        </div>
        <div class="hotel-list">
          ${hotels
            .slice(0, 8)
            .map((item) => {
              const m = item.metadata || {};
              const img = (m.images && m.images[0]) || "/static/img/hotel-exterior.svg";
              const cur = esc(m.currency || "USD");
              return `
                <article class="card hotel-card">
                  <div class="hotel-visual">
                    <img src="${esc(img)}" alt="${esc(m.hotel_name)}" class="hotel-img" onerror="this.src='/static/img/hotel-exterior.svg'" />
                    ${m.star_rating ? `<span class="star-pill">${m.star_rating}★</span>` : ""}
                    <span class="visual-label">${esc(m.inventory_source || "TBO SANDBOX INVENTORY")}</span>
                  </div>
                  <div class="hotel-mid">
                    <div class="row-actions" style="gap:0.4rem;margin-bottom:0.25rem;">
                      <span class="badge badge-success">${esc(m.inventory_source)}</span>
                      <span class="badge badge-neutral">Code: ${esc(m.provider_hotel_code)}</span>
                    </div>
                    <h3 style="margin:0.15rem 0;">${esc(m.hotel_name)}</h3>
                    <p class="muted" style="font-size:0.8rem;margin:0.15rem 0 0.45rem;">${esc(m.address || m.city || "")}</p>
                    <div class="badge-row">
                      <span class="badge badge-info">${esc(m.best_room_category)}</span>
                      <span class="badge badge-neutral">Meal: ${esc(m.best_meal_plan || "Unknown")}</span>
                      <span class="badge ${m.best_refundability === true ? "badge-success" : m.best_refundability === false ? "badge-crimson" : "badge-neutral"}">${m.best_refundability === true ? "Refundable" : m.best_refundability === false ? "Non-Refundable" : "Refundability Unknown"}</span>
                      <span class="badge badge-neutral">Payment: ${esc(m.best_payment_terms || "Unknown")}</span>
                    </div>
                  </div>
                  <div class="hotel-price-col">
                    <span class="badge badge-info">${m.room_offer_count} LIVE ROOM OFFERS</span>
                    <div class="price-main mono-num">${cur} ${Number(m.total_payable || 0).toFixed(2)}</div>
                    <span class="muted" style="font-size:0.74rem;">Base ${cur} ${Number(m.base_price || 0).toFixed(2)} + Tax ${cur} ${Number(m.tax_amount || 0).toFixed(2)}</span>
                    <span class="badge badge-warning" style="margin-top:0.45rem;">READ-ONLY · BOOKING DISABLED</span>
                  </div>
                </article>`;
            })
            .join("")}
        </div>
      </div>`;
  }

  function bindEvents() {
    document.getElementById("agent-search-form").addEventListener("submit", runSearch);
    document.getElementById("agent-city").addEventListener("change", () => {
      const cVal = document.getElementById("agent-city").value;
      const sVal = document.getElementById("filter-state")?.value || "all";
      populateMandalOptions(sVal, cVal === "All" ? "all" : cVal);
      runSearch();
    });
    document.getElementById("agent-sort").addEventListener("change", () => runSearch());
    document.getElementById("agent-source-mode")?.addEventListener("change", () => runSearch());

    document.getElementById("filter-state")?.addEventListener("change", () => {
      const sVal = document.getElementById("filter-state").value;
      if (sVal !== "all") {
        document.getElementById("agent-city").value = "All";
      }
      populateMandalOptions(sVal, "all");
      runSearch();
    });

    document.getElementById("filter-mandal")?.addEventListener("change", () => runSearch());

    [
      "filter-budget", "filter-stars", "filter-meal",
      "filter-ac", "filter-bed", "filter-payment",
      "filter-spa", "filter-pool", "filter-refundable",
      "filter-veg", "filter-nonveg", "filter-accessible",
    ].forEach((id) => document.getElementById(id)?.addEventListener("change", renderHotelList));

    document.getElementById("btn-clear-filters").addEventListener("click", () => {
      if (document.getElementById("filter-state")) document.getElementById("filter-state").value = "all";
      if (document.getElementById("filter-mandal")) document.getElementById("filter-mandal").value = "all";
      document.getElementById("filter-budget").value = "all";
      document.getElementById("filter-stars").value = "0";
      document.getElementById("filter-meal").value = "all";
      if (document.getElementById("filter-ac")) document.getElementById("filter-ac").value = "all";
      if (document.getElementById("filter-bed")) document.getElementById("filter-bed").value = "all";
      if (document.getElementById("filter-payment")) document.getElementById("filter-payment").value = "all";
      document.getElementById("filter-spa").checked = false;
      document.getElementById("filter-pool").checked = false;
      document.getElementById("filter-refundable").checked = false;
      if (document.getElementById("filter-veg")) document.getElementById("filter-veg").checked = false;
      if (document.getElementById("filter-nonveg")) document.getElementById("filter-nonveg").checked = false;
      if (document.getElementById("filter-accessible")) document.getElementById("filter-accessible").checked = false;
      populateMandalOptions("all", document.getElementById("agent-city").value === "All" ? "all" : document.getElementById("agent-city").value);
      runSearch();
    });

    document.getElementById("btn-open-map")?.addEventListener("click", openMapModal);
    document.getElementById("btn-close-map")?.addEventListener("click", () => {
      document.getElementById("map-modal").hidden = true;
    });
    document.getElementById("map-modal")?.addEventListener("click", (e) => {
      if (e.target.id === "map-modal") e.target.hidden = true;
    });

    document.getElementById("btn-skip-routing-anim").addEventListener("click", () => {
      state.skipAnimation = true;
      if (state.lastResponse) {
        renderRoutingStrip(state.lastResponse.routing, state.lastResponse.dedup);
      }
      onToast("Routing animation skipped.", "ok");
    });

    document.getElementById("btn-open-compare").addEventListener("click", openCompareDrawer);
    document.getElementById("btn-close-compare").addEventListener("click", closeCompareDrawer);
    document.getElementById("compare-backdrop").addEventListener("click", closeCompareDrawer);

    document.getElementById("btn-open-general-terms").addEventListener("click", () => openTermsModal(null));
    document.getElementById("btn-close-terms").addEventListener("click", () => {
      document.getElementById("terms-modal").hidden = true;
    });
    document.getElementById("terms-modal").addEventListener("click", (e) => {
      if (e.target.id === "terms-modal") e.target.hidden = true;
    });
  }

  return {
    async init() {
      state.datePicker = createDateRangePicker({
        checkInInputId: "agent-checkin",
        checkOutInputId: "agent-checkout",
        triggerBtnId: "btn-date-range-trigger",
        popoverId: "date-range-popover",
        onApply: () => runSearch(),
      });
      state.occPicker = createOccupancyPicker({
        adultsInputId: "agent-adults",
        childrenInputId: "agent-children",
        roomsInputId: "agent-rooms",
        triggerBtnId: "btn-occupancy-trigger",
        popoverId: "occupancy-popover",
        onApply: () => runSearch(),
      });
      bindEvents();
      await initDestinations();
      await runSearch();
    },
    runSearch,
  };
}
