/**
 * Guest Experience & Hotel Detail Controller (Milestones 3.3D & 3.3E).
 * Handles: Guest Home, Saved Hotels, My Bookings + Printable Synthetic Receipt,
 * My Reviews (verified 6-category ratings), Notifications, Profile,
 * and the Dedicated Hotel Detail View with live server-side minor-unit pricing.
 */

import { api } from "./api-client.js";

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function fmtMinorINR(minor) {
  return "₹" + (Number(minor || 0) / 100).toLocaleString("en-IN", { maximumFractionDigits: 0 });
}

export function createGuestController({ onToast, onNavigate, onRequireAuth }) {
  const state = {
    currentUser: null,
    detailHotelCode: null,
    detailData: null,
    pendingConsentPayload: null,
  };

  function setUser(user) {
    state.currentUser = user;
  }

  async function renderGuestSection(section) {
    const host = document.getElementById("guest-section-host");
    if (!host) return;
    if (!state.currentUser && section !== "home") {
      host.innerHTML = `
        <div class="card panel">
          <h3>Sign In Required</h3>
          <p class="muted">Please sign in to access your bookings, saved hotels, reviews, and notifications.</p>
          <button type="button" class="btn btn-primary btn-sm" id="btn-guest-open-login">Sign In / Register</button>
        </div>
      `;
      document.getElementById("btn-guest-open-login")?.addEventListener("click", onRequireAuth);
      return;
    }

    host.innerHTML = `<div class="skeleton-card" aria-hidden="true"></div>`;

    if (section === "home") {
      const name = state.currentUser ? state.currentUser.full_name : "Traveler";
      host.innerHTML = `
        <div class="card exec-hero">
          <div>
            <span class="badge badge-crimson">TBO ROUTEIQ · AI-POWERED MULTI-SUPPLIER OPTIMIZATION</span>
            <h2>Find Your Perfect Stay</h2>
            <p class="muted">Welcome back, ${esc(name)}. Discover competitive hotel offers through intelligent multi-supplier optimization, highway route planning, and live travel assistance.</p>
          </div>
          <div class="row-actions">
            <button type="button" class="btn btn-primary" id="btn-gh-explore">Explore Hotels</button>
            <button type="button" class="btn btn-ghost" id="btn-gh-route">Route Planner</button>
            <button type="button" class="btn btn-ghost" id="btn-gh-ta">Travel Assistant</button>
          </div>
        </div>
      `;
      document.getElementById("btn-gh-explore")?.addEventListener("click", () => onNavigate("b2c"));
      document.getElementById("btn-gh-route")?.addEventListener("click", () => onNavigate("corridor"));
      document.getElementById("btn-gh-ta")?.addEventListener("click", () => onNavigate("travel-assistant"));
      return;
    }

    if (section === "saved") {
      const res = await api.guestSaved();
      const items = res.ok ? res.data.saved_hotels || [] : [];
      host.innerHTML = `
        <div class="card panel">
          <h3>Saved Hotels (${items.length})</h3>
          <div class="corridor-card-grid">
            ${items
              .map(
                (h) => `
              <article class="elevated-box">
                <span class="star-badge">${h.star_rating}★</span>
                <h4 style="margin:0.4rem 0 0.2rem;">${esc(h.hotel_name)}</h4>
                <p class="muted">${esc(h.city_name)}${h.state ? `, ${esc(h.state)}` : ""}</p>
                <div class="row-actions" style="margin-top:0.6rem;">
                  <button type="button" class="btn btn-primary btn-sm btn-view-detail" data-code="${esc(h.hotel_code)}">View Hotel</button>
                  <button type="button" class="btn btn-ghost btn-sm btn-rm-saved" data-code="${esc(h.hotel_code)}">Remove</button>
                </div>
              </article>`
              )
              .join("") || `<p class="muted">No saved hotels yet. Click Save on any hotel in Explore Hotels.</p>`}
          </div>
        </div>
      `;
      host.querySelectorAll(".btn-view-detail").forEach((b) =>
        b.addEventListener("click", () => openHotelDetail(b.dataset.code))
      );
      host.querySelectorAll(".btn-rm-saved").forEach((b) =>
        b.addEventListener("click", async () => {
          await api.guestRemoveSaved(b.dataset.code);
          onToast("Removed from saved hotels.", "ok");
          renderGuestSection("saved");
        })
      );
      return;
    }

    if (section === "bookings") {
      const res = await api.guestBookings();
      const items = res.ok ? res.data.bookings || [] : [];
      host.innerHTML = `
        <div class="card panel">
          <h3>My Bookings (${items.length})</h3>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Ref</th><th>Hotel</th><th>Stay</th><th>Meal / Diet</th><th>Room</th><th>Total</th><th>Status</th><th>Receipt</th></tr></thead>
              <tbody>
                ${items
                  .map(
                    (b) => `<tr>
                    <td><code>${esc(b.booking_ref)}</code></td>
                    <td><strong>${esc(b.hotel_name)}</strong></td>
                    <td>${esc(b.check_in)} &rarr; ${esc(b.check_out)}</td>
                    <td>${esc(b.meal_plan_code)} · ${esc(b.dietary_preference)}</td>
                    <td>${b.room_number ? `Room ${esc(b.room_number)}` : "Assigned at check-in"}</td>
                    <td><strong>${fmtMinorINR(b.total_minor)}</strong></td>
                    <td><span class="badge badge-info">${esc(b.status)}</span></td>
                    <td><button type="button" class="btn btn-ghost btn-sm btn-open-receipt" data-ref="${esc(b.booking_ref)}">Receipt</button></td>
                  </tr>`
                  )
                  .join("") || `<tr><td colspan="8" class="muted">No bookings yet.</td></tr>`}
              </tbody>
            </table>
          </div>
        </div>
      `;
      host.querySelectorAll(".btn-open-receipt").forEach((b) =>
        b.addEventListener("click", () => openReceiptModal(b.dataset.ref))
      );
      return;
    }

    if (section === "reviews") {
      const res = await api.guestReviews();
      const eligible = res.ok ? res.data.eligible_bookings || [] : [];
      const reviews = res.ok ? res.data.reviews || [] : [];
      host.innerHTML = `
        <div class="card panel">
          <h3>Submit Verified Stay Feedback</h3>
          ${
            eligible.length
              ? `
            <form id="guest-review-form" class="pms-form-grid">
              <label class="field"><span>Completed Booking</span><select name="booking_id">${eligible.map((e) => `<option value="${e.booking_id}">${esc(e.booking_ref)} — ${esc(e.hotel_name)}</option>`).join("")}</select></label>
              <label class="field"><span>Cleanliness (1-5)</span><input type="number" name="cleanliness" min="1" max="5" value="5" required /></label>
              <label class="field"><span>Staff (1-5)</span><input type="number" name="staff" min="1" max="5" value="5" required /></label>
              <label class="field"><span>Food (1-5)</span><input type="number" name="food" min="1" max="5" value="4" required /></label>
              <label class="field"><span>Comfort (1-5)</span><input type="number" name="comfort" min="1" max="5" value="5" required /></label>
              <label class="field"><span>Location (1-5)</span><input type="number" name="location" min="1" max="5" value="5" required /></label>
              <label class="field"><span>Value for Money (1-5)</span><input type="number" name="value_for_money" min="1" max="5" value="4" required /></label>
              <label class="field" style="grid-column:1/-1;"><span>Written Feedback</span><input type="text" name="comment" placeholder="Share your experience..." /></label>
              <div class="field field-cta"><button type="submit" class="btn btn-primary btn-sm">Submit Verified Review</button></div>
            </form>`
              : `<p class="muted">No checked-out stays currently awaiting feedback.</p>`
          }
        </div>
        <div class="card panel">
          <h3>My Submitted Reviews (${reviews.length})</h3>
          <div class="reviews-stack">
            ${reviews
              .map(
                (r) => `
              <div class="elevated-box review-card">
                <div class="review-head"><strong>${esc(r.hotel_name)}</strong> · <code>${esc(r.booking_ref)}</code> <span class="badge badge-warning">${r.overall_rating} / 5</span></div>
                <p style="margin:0.4rem 0;">${r.comment || "<em class='muted'>No comment</em>"}</p>
                ${r.response_text ? `<div class="owner-reply-box"><strong>Hotel Owner Response:</strong> ${r.response_text}</div>` : ""}
              </div>`
              )
              .join("") || `<p class="muted">You haven't submitted any reviews yet.</p>`}
          </div>
        </div>
      `;
      document.getElementById("guest-review-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const r = await api.guestSubmitReview({
          booking_id: Number(fd.get("booking_id")),
          cleanliness: Number(fd.get("cleanliness")),
          staff: Number(fd.get("staff")),
          food: Number(fd.get("food")),
          comfort: Number(fd.get("comfort")),
          location: Number(fd.get("location")),
          value_for_money: Number(fd.get("value_for_money")),
          comment: String(fd.get("comment") || ""),
        });
        onToast(r.ok ? "Verified review submitted!" : r.data?.detail || "Submission failed.", r.ok ? "ok" : "err");
        if (r.ok) renderGuestSection("reviews");
      });
      return;
    }

    if (section === "notifications") {
      const res = await api.authNotifications();
      const items = res.ok ? res.data.notifications || [] : [];
      host.innerHTML = `
        <div class="card panel">
          <h3>Notifications (${items.length})</h3>
          <div class="timeline-list">
            ${items
              .map(
                (n) => `
              <div class="timeline-item ${n.is_read ? "" : "ev-ok"}">
                <div class="timeline-head"><strong>${esc(n.title)}</strong><span>${esc(n.created_at.slice(0, 16))}</span></div>
                <p class="muted" style="margin:0.2rem 0 0.4rem;">${esc(n.message)}</p>
                ${n.is_read ? "" : `<button type="button" class="btn btn-ghost btn-sm btn-read-notif" data-id="${n.id}">Mark Read</button>`}
              </div>`
              )
              .join("") || `<p class="muted">You're all caught up.</p>`}
          </div>
        </div>
      `;
      host.querySelectorAll(".btn-read-notif").forEach((b) =>
        b.addEventListener("click", async () => {
          await api.authReadNotification(Number(b.dataset.id));
          renderGuestSection("notifications");
        })
      );
      return;
    }

    if (section === "profile") {
      const u = state.currentUser;
      host.innerHTML = `
        <div class="card panel">
          <h3>My Profile &amp; Session</h3>
          <div class="kv-list" style="margin-bottom:0.85rem;">
            <div><span>Email</span><code>${esc(u.email)}</code></div>
            <div><span>Roles</span><strong>${esc((u.roles || []).join(", "))}</strong></div>
            <div><span>Account Status</span><span class="badge badge-success">${esc(u.account_status)}</span></div>
            <div><span>Session Expires</span><code>${esc((u.expires_at || "").slice(0, 19))}</code></div>
          </div>
          <form id="guest-profile-form" class="pms-form-grid">
            <label class="field"><span>Full Name</span><input name="full_name" value="${esc(u.full_name)}" required /></label>
            <label class="field"><span>Phone</span><input name="phone" value="${esc(u.phone || "")}" /></label>
            <div class="field field-cta"><button type="submit" class="btn btn-primary btn-sm">Save Profile</button></div>
          </form>
        </div>
      `;
      document.getElementById("guest-profile-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const r = await api.authUpdateProfile({
          full_name: String(fd.get("full_name")),
          phone: String(fd.get("phone") || ""),
        });
        onToast(r.ok ? "Profile updated." : r.data?.detail || "Update failed.", r.ok ? "ok" : "err");
      });
    }
  }

  async function openReceiptModal(bookingRef) {
    const res = await api.guestReceipt(bookingRef);
    if (!res.ok) {
      onToast(res.data?.detail || "Unable to load receipt.", "err");
      return;
    }
    const r = res.data.receipt;
    const modal = document.getElementById("hotel-detail-modal");
    document.getElementById("hotel-detail-title").textContent = `Synthetic Booking Receipt — ${r.booking_ref}`;
    document.getElementById("hotel-detail-body").innerHTML = `
      <div class="elevated-box">
        <span class="badge badge-warning">${esc(res.data.disclosure)}</span>
        <div class="kv-list" style="margin-top:0.75rem;">
          <div><span>Booking Ref</span><code>${esc(r.booking_ref)}</code></div>
          <div><span>Correlation ID</span><code>${esc(r.correlation_id)}</code></div>
          <div><span>Property</span><strong>${esc(r.hotel_name)} (${esc(r.city_name)})</strong></div>
          <div><span>Guest</span><span>${esc(r.guest_name)}</span></div>
          <div><span>Stay Dates</span><span>${esc(r.check_in)} &rarr; ${esc(r.check_out)}</span></div>
          <div><span>Allocated Room</span><span>${r.room_number ? `Room ${esc(r.room_number)} (${esc(r.category || "")})` : "Assigned at Check-in"}</span></div>
          <div><span>Meal Plan / Diet</span><span>${esc(r.meal_plan_code)} / ${esc(r.dietary_preference)}</span></div>
          <div><span>Room Subtotal</span><span>${fmtMinorINR(r.room_subtotal_minor)}</span></div>
          <div><span>Meal Charges</span><span>${fmtMinorINR(r.meal_total_minor)}</span></div>
          <div><span>Taxes &amp; Fees</span><span>${fmtMinorINR(r.tax_minor + r.fees_minor)}</span></div>
          <div><span>Total Amount</span><strong>${fmtMinorINR(r.total_minor)} (${esc(r.currency)})</strong></div>
          <div><span>Status</span><span class="badge badge-success">${esc(r.status)}</span></div>
        </div>
        <div class="row-actions" style="margin-top:0.8rem;">
          <button type="button" class="btn btn-primary btn-sm" onclick="window.print()">Print Receipt</button>
        </div>
      </div>
    `;
    modal.hidden = false;
  }

  async function openHotelDetail(hotelCode) {
    const modal = document.getElementById("hotel-detail-modal");
    const body = document.getElementById("hotel-detail-body");
    const title = document.getElementById("hotel-detail-title");
    modal.hidden = false;
    title.textContent = "Loading Property Details...";
    body.innerHTML = `<div class="skeleton-card" aria-hidden="true"></div>`;

    const check_in = document.getElementById("agent-checkin")?.value || "2027-02-15";
    const check_out = document.getElementById("agent-checkout")?.value || "2027-02-17";
    const adults = Number(document.getElementById("agent-adults")?.value || 2);
    const children = Number(document.getElementById("agent-children")?.value || 0);
    const roomsCount = Number(document.getElementById("agent-rooms")?.value || 1);
    const childrenAges = Array.isArray(window.__routeiqChildrenAges)
      ? window.__routeiqChildrenAges
      : Array.from({ length: children }, () => 7);

    const res = await api.getHotelDetail(hotelCode, { check_in, check_out, adults, children });
    if (!res.ok) {
      body.innerHTML = `<p class="muted">${esc(res.data?.detail || "Unable to load hotel.")}</p>`;
      return;
    }

    state.detailHotelCode = hotelCode;
    state.detailData = res.data;
    const h = res.data.hotel;
    const rooms = res.data.rooms || [];
    const mps = res.data.meal_plans || [];
    const diets = res.data.dietary_options || [];
    const reviews = res.data.reviews || [];

    title.textContent = `${h.hotel_name} (${h.star_rating}★)`;
    body.innerHTML = `
      <div class="detail-gallery">
        ${(res.data.gallery || [])
          .map(
            (g) => `
          <figure class="detail-fig">
            <img src="${esc(g.url)}" alt="${esc(g.caption)}" />
            <figcaption>${esc(g.caption)}</figcaption>
          </figure>`
          )
          .join("")}
      </div>

      <div class="elevated-box" style="margin-bottom:0.85rem;">
        <p style="margin:0 0 0.35rem;"><strong>${esc(h.city_name)}${h.state ? `, ${esc(h.state)}` : ""}</strong> · ${esc(h.address)}</p>
        <p class="muted" style="margin:0;">${esc(h.description || h.nearby_attractions || "")}</p>
        <div class="chips-row" style="margin-top:0.5rem;">
          ${h.facilities?.food ? `<span class="badge badge-neutral">Dining Available</span>` : ""}
          ${h.facilities?.spa ? `<span class="badge badge-neutral">Spa</span>` : ""}
          ${h.facilities?.pool ? `<span class="badge badge-neutral">Pool</span>` : ""}
          ${diets.filter((d) => d.is_available).map((d) => `<span class="badge badge-success">${esc(d.label)}</span>`).join("")}
        </div>
      </div>

      ${
        rooms.length > 0
          ? `
        <div class="elevated-box" style="margin-bottom:0.85rem;">
          <h4>Direct Inventory Rooms (${check_in} &rarr; ${check_out}, ${res.data.nights}N · ${adults}A, ${children}C, ${roomsCount}R)</h4>
          <div class="pms-form-grid" style="margin-bottom:0.75rem;">
            <label class="field">
              <span>Meal Plan</span>
              <select id="detail-meal-plan">
                ${(mps.length ? mps : [{ plan_code: "RO", plan_name: "Room Only" }, { plan_code: "BB", plan_name: "Breakfast Included" }])
                  .map((m) => `<option value="${esc(m.plan_code)}">${esc(m.plan_name)}</option>`)
                  .join("")}
              </select>
            </label>
            <label class="field">
              <span>Dietary Preference (Separate)</span>
              <select id="detail-diet">
                <option value="none">No Preference</option>
                ${diets.filter((d) => d.is_available).map((d) => `<option value="${esc(d.diet_type)}">${esc(d.label)}</option>`).join("")}
              </select>
            </label>
            <label class="field">
              <span>Extra Beds</span>
              <select id="detail-extra-beds">
                <option value="0" selected>0 Extra Beds</option>
                <option value="1">1 Extra Bed (+${fmtMinorINR(res.data.pricing_rule?.extra_bed_rate_minor || 90000)}/N)</option>
              </select>
            </label>
            <label class="field">
              <span>Optional Extras</span>
              <select id="detail-extra-opt">
                <option value="">None</option>
                <option value="airport_transfer">Airport Transfer (+₹1,200)</option>
                <option value="late_checkout">Late Check-Out 2 PM (+₹750)</option>
              </select>
            </label>
          </div>
          <div id="detail-live-breakdown" class="elevated-box" style="margin-bottom:0.75rem;background:var(--bg);" aria-live="polite">
            <span class="muted" style="font-size:0.78rem;">Select options above to view live server-authoritative occupancy breakdown.</span>
          </div>
          <div class="detail-rooms-list">
            ${rooms
              .map(
                (r) => `
              <div class="detail-room-row">
                <div>
                  <strong>Room ${esc(r.room_number)} · ${esc(r.category)} (${r.ac_type === "ac" ? "AC" : "Non-AC"})</strong>
                  <div class="muted" style="font-size:0.76rem;">${esc(r.bed_type)} bed · Max ${r.max_occupancy} guests · ${r.wifi ? "Wi-Fi · " : ""}${r.balcony ? "Balcony · " : ""}${r.accessible ? "Accessible" : ""}</div>
                </div>
                <div style="text-align:right;">
                  <strong class="mono-num">${fmtMinorINR(r.price_breakdown_ro.total_minor)}</strong>
                  <div class="muted" style="font-size:0.72rem;">Base Room Only (${res.data.nights}N incl. tax/fees)</div>
                  ${
                    r.available
                      ? `<button type="button" class="btn btn-primary btn-sm btn-reserve-direct" data-room-id="${r.id}" style="margin-top:0.3rem;">Reserve Room</button>`
                      : `<span class="badge badge-crimson">${esc(r.availability_note)}</span>`
                  }
                </div>
              </div>`
              )
              .join("")}
          </div>
        </div>`
          : `<div class="elevated-box" style="margin-bottom:0.85rem;"><p class="muted" style="margin:0;">This catalog property uses RouteIQ multi-supplier live rates. Use <strong>Select Room</strong> on the hotel card to revalidate and book through the supplier failover checkout.</p></div>`
      }

      <div class="elevated-box" style="margin-bottom:0.85rem;">
        <h4>Verified Guest Reviews (${res.data.review_summary.count}) ${res.data.review_summary.average_rating ? `· ${res.data.review_summary.average_rating} / 5` : ""}</h4>
        ${
          reviews.length
            ? reviews
                .map(
                  (rv) => `
              <div class="review-card" style="padding:0.5rem 0;border-bottom:1px solid var(--border);">
                <div class="review-head"><strong>${esc(rv.guest_name)}</strong> <span class="badge badge-warning">${rv.overall_rating} / 5</span></div>
                <p style="margin:0.3rem 0;">${rv.comment || ""}</p>
                ${rv.response_text ? `<div class="owner-reply-box"><strong>Owner Reply:</strong> ${rv.response_text}</div>` : ""}
              </div>`
                )
                .join("")
            : `<p class="muted" style="margin:0;">No verified guest reviews recorded yet for this property.</p>`
        }
      </div>

      <div class="elevated-box">
        <h4>Booking Policies</h4>
        <ul class="terms-list">${(res.data.policies || []).map((p) => `<li>${esc(p)}</li>`).join("")}</ul>
      </div>
    `;

    let activeAbort = null;
    let debounceTimer = null;
    const firstRoomId = rooms[0]?.id;

    async function refreshLiveBreakdown(roomId = firstRoomId) {
      const box = document.getElementById("detail-live-breakdown");
      if (!box || !roomId) return;
      if (activeAbort) activeAbort.abort();
      activeAbort = new AbortController();
      const mealCode = document.getElementById("detail-meal-plan")?.value || "RO";
      const extraBeds = Number(document.getElementById("detail-extra-beds")?.value || 0);
      const extraOpt = document.getElementById("detail-extra-opt")?.value || "";
      try {
        const q = await api.calculatePricing(
          {
            hotel_code: hotelCode,
            room_id: roomId,
            check_in,
            check_out,
            adults,
            children,
            children_ages: childrenAges,
            rooms_count: roomsCount,
            meal_plan_code: mealCode,
            extra_beds: extraBeds,
            selected_extras: extraOpt ? [extraOpt] : [],
          },
          { signal: activeAbort.signal }
        );
        if (!q.ok) {
          box.innerHTML = `<span class="muted">${esc(q.data?.detail || "Occupancy exceeds room policy.")}</span>`;
          return;
        }
        const pr = q.data.pricing;
        box.innerHTML = `
          <div class="kv-list" style="margin:0;border:none;padding:0;">
            <div><span>Room Charges (${pr.nights}N &times; ${pr.rooms_count}R)</span><span class="mono-num">${fmtMinorINR(pr.room_subtotal_minor)}</span></div>
            <div><span>Additional Adult Charges (${pr.extra_adult_count} extra)</span><span class="mono-num">${fmtMinorINR(pr.extra_adult_minor)}</span></div>
            <div><span>Child Charges (${pr.complimentary_children} complimentary)</span><span class="mono-num">${fmtMinorINR(pr.child_charges_minor)}</span></div>
            <div><span>Meal Plan (${esc(pr.meal_plan_code)})</span><span class="mono-num">${fmtMinorINR(pr.meal_total_minor)}</span></div>
            <div><span>Extras &amp; Extra Beds</span><span class="mono-num">${fmtMinorINR(pr.extras_minor)}</span></div>
            <div><span>Taxes &amp; Mandatory Fees</span><span class="mono-num">${fmtMinorINR(pr.tax_minor + pr.fees_minor)}</span></div>
            <div><strong>Final Payable Amount</strong><strong class="mono-num" style="color:var(--success);font-size:1.05rem;">${fmtMinorINR(pr.total_minor)}</strong></div>
          </div>
        `;
      } catch (err) {
        if (err?.name !== "AbortError") {
          box.innerHTML = `<span class="muted">Unable to recalculate price right now.</span>`;
        }
      }
    }

    const scheduleRecalc = () => {
      clearTimeout(debounceTimer);
      debounceTimer = setTimeout(() => refreshLiveBreakdown(firstRoomId), 180);
    };
    ["detail-meal-plan", "detail-extra-beds", "detail-extra-opt"].forEach((id) => {
      document.getElementById(id)?.addEventListener("change", scheduleRecalc);
    });
    if (firstRoomId) refreshLiveBreakdown(firstRoomId);

    body.querySelectorAll(".btn-reserve-direct").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!state.currentUser) {
          modal.hidden = true;
          onRequireAuth();
          return;
        }
        const roomId = Number(btn.dataset.roomId);
        const mealCode = document.getElementById("detail-meal-plan")?.value || "RO";
        const dietPref = document.getElementById("detail-diet")?.value || "none";
        const extraBeds = Number(document.getElementById("detail-extra-beds")?.value || 0);
        const extraOpt = document.getElementById("detail-extra-opt")?.value || "";
        const quote = await api.guestQuote({
          hotel_code: hotelCode,
          room_id: roomId,
          check_in,
          check_out,
          adults,
          children,
          children_ages: childrenAges,
          rooms_count: roomsCount,
          meal_plan_code: mealCode,
          extra_beds: extraBeds,
          selected_extras: extraOpt ? [extraOpt] : [],
        });
        if (!quote.ok) {
          onToast(quote.data?.detail || "Quote failed.", "err");
          return;
        }
        const expectedTotal = quote.data.pricing.total_minor;
        const bk = await api.guestCreateBooking({
          idempotency_key: `idem-direct-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`,
          hotel_code: hotelCode,
          room_id: roomId,
          guest_name: state.currentUser.full_name,
          guest_email: state.currentUser.email,
          check_in,
          check_out,
          adults,
          children,
          children_ages: childrenAges,
          rooms_count: roomsCount,
          meal_plan_code: mealCode,
          dietary_preference: dietPref,
          extra_beds: extraBeds,
          selected_extras: extraOpt ? [extraOpt] : [],
          expected_total_minor: expectedTotal,
          price_change_consent: false,
        });
        if (bk.ok && bk.data.status === "CONFIRMED") {
          onToast(`Confirmed ${bk.data.booking.booking_ref} (Room ${bk.data.allocation.room_number})!`, "ok");
          openReceiptModal(bk.data.booking.booking_ref);
        } else {
          onToast(bk.data?.detail || bk.data?.message || "Reservation failed.", "err");
        }
      });
    });
  }

  function init() {
    document.getElementById("btn-close-hotel-detail")?.addEventListener("click", () => {
      document.getElementById("hotel-detail-modal").hidden = true;
    });
    document.getElementById("hotel-detail-modal")?.addEventListener("click", (e) => {
      if (e.target.id === "hotel-detail-modal") e.target.hidden = true;
    });
  }

  return { init, setUser, renderGuestSection, openHotelDetail };
}
