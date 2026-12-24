/**
 * Authenticated Hotel Owner Portal module (Milestones 3.3C, 3.3D, 3.3E).
 * Supports all 14 Owner Portal sections backed strictly by live SQLite records:
 * Dashboard, My Properties, Room Management, Room Allocation, Bookings,
 * Availability Calendar, Housekeeping, Maintenance, Food & Dining,
 * Pricing, Guest Reviews, Reports, and Settings.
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

export function createOwnerController({ onToast }) {
  const state = {
    activeSection: "dashboard",
    selectedHotelCode: "",
    properties: [],
    currentUser: null,
  };

  function setUser(user) {
    state.currentUser = user;
    state.properties = user?.owned_properties || [];
    if (!state.selectedHotelCode && state.properties.length > 0) {
      state.selectedHotelCode = state.properties[0].hotel_code;
    }
    renderPropertySelector();
  }

  function renderPropertySelector() {
    const sel = document.getElementById("owner-property-select");
    if (!sel) return;
    if (state.properties.length === 0) {
      sel.innerHTML = `<option value="">No assigned properties</option>`;
      return;
    }
    sel.innerHTML = state.properties
      .map(
        (p) =>
          `<option value="${esc(p.hotel_code)}" ${
            p.hotel_code === state.selectedHotelCode ? "selected" : ""
          }>${esc(p.hotel_name)} (${esc(p.city_name)})</option>`
      )
      .join("");
  }

  async function renderSection(section = state.activeSection) {
    state.activeSection = section;
    const host = document.getElementById("owner-section-host");
    if (!host) return;
    host.innerHTML = `<div class="skeleton-card" aria-hidden="true"></div>`;

    const hc = state.selectedHotelCode;

    if (section === "dashboard") {
      const res = await api.ownerDashboard(hc);
      if (!res.ok) {
        host.innerHTML = `<div class="card panel"><p class="muted">${esc(res.data?.detail || "Unable to load owner dashboard.")}</p></div>`;
        return;
      }
      if (res.data.properties?.length && !state.properties.length) {
        state.properties = res.data.properties;
        state.selectedHotelCode = state.properties[0].hotel_code;
        renderPropertySelector();
      }
      const m = res.data.metrics;
      const kpis = [
        ["Total Rooms", m.total_rooms, "Active inventory"],
        ["Available Rooms", m.available_rooms, "Ready to allocate today"],
        ["Occupied Rooms", m.occupied_rooms, "Checked-in guests"],
        ["Reserved Rooms", m.reserved_rooms, "Confirmed for today"],
        ["Maintenance Blocks", m.maintenance_blocks, "Active room blocks"],
        ["Today's Arrivals", m.todays_arrivals, res.data.as_of],
        ["Today's Departures", m.todays_departures, res.data.as_of],
        ["Occupancy Rate", `${m.occupancy_rate_pct}%`, "Live DB ratio"],
        ["Recorded Booking Value", fmtMinorINR(m.recorded_booking_value_minor), "Confirmed & completed"],
        [
          "Verified Guest Rating",
          m.average_verified_rating !== null ? `${m.average_verified_rating} / 5` : "No reviews yet",
          `${m.verified_review_count} approved review(s)`,
        ],
      ];
      host.innerHTML = `
        <div class="owner-kpi-grid">
          ${kpis
            .map(
              ([lbl, val, sub]) => `
            <div class="card owner-kpi-card">
              <span class="muted">${esc(lbl)}</span>
              <strong class="mono-num">${esc(val)}</strong>
              <small class="muted">${esc(sub)}</small>
            </div>`
            )
            .join("")}
        </div>
      `;
      return;
    }

    if (section === "properties") {
      const res = await api.ownerProperties();
      const props = res.ok ? res.data.properties || [] : [];
      host.innerHTML = `
        <div class="card panel">
          <div class="panel-header"><div><h3>My Assigned Properties</h3><p class="muted">Property-level access is strictly isolated to explicitly approved synthetic demo properties.</p></div></div>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Property</th><th>City</th><th>Stars</th><th>Active Rooms</th><th>Approval</th><th>Source</th></tr></thead>
              <tbody>
                ${props
                  .map(
                    (p) => `<tr>
                    <td><strong>${esc(p.hotel_name)}</strong></td>
                    <td>${esc(p.city_name)}</td>
                    <td>${p.star_rating}★</td>
                    <td>${p.active_rooms}</td>
                    <td><span class="badge ${p.ownership_status === "approved" ? "badge-success" : "badge-warning"}">${esc(p.ownership_status)}</span></td>
                    <td><span class="badge badge-neutral">${esc(p.data_source)}</span></td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
        <div class="card panel">
          <h3>Submit New Synthetic Property (Requires Admin Approval)</h3>
          <form id="owner-new-prop-form" class="pms-form-grid">
            <label class="field"><span>Property Name</span><input type="text" name="hotel_name" required placeholder="e.g., Horizon Courtyard Bengaluru" /></label>
            <label class="field"><span>City</span><input type="text" name="city_name" required value="Bengaluru" /></label>
            <label class="field"><span>State</span><input type="text" name="state" value="Karnataka" /></label>
            <label class="field"><span>Area / Locality</span><input type="text" name="mandal_locality" value="Indiranagar" /></label>
            <label class="field"><span>Stars</span><select name="star_rating"><option>3</option><option selected>4</option><option>5</option></select></label>
            <label class="field"><span>Address</span><input type="text" name="address" required placeholder="100 Feet Road, Indiranagar" /></label>
            <div class="field field-cta"><button type="submit" class="btn btn-primary btn-sm">Submit Property</button></div>
          </form>
        </div>
      `;
      document.getElementById("owner-new-prop-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const r = await api.ownerSubmitProperty({
          hotel_name: fd.get("hotel_name"),
          city_name: fd.get("city_name"),
          state: fd.get("state"),
          mandal_locality: fd.get("mandal_locality"),
          star_rating: Number(fd.get("star_rating")),
          address: fd.get("address"),
        });
        onToast(r.ok ? "Property submitted for admin approval." : r.data?.detail || "Submission failed.", r.ok ? "ok" : "err");
        if (r.ok) renderSection("properties");
      });
      return;
    }

    if (section === "rooms") {
      const res = await api.ownerRooms(hc);
      const rooms = res.ok ? res.data.rooms || [] : [];
      host.innerHTML = `
        <div class="card panel">
          <h3>Add Room to Inventory</h3>
          <form id="owner-add-room-form" class="pms-form-grid">
            <label class="field"><span>Room #</span><input name="room_number" required placeholder="e.g., 401" /></label>
            <label class="field"><span>Floor</span><input type="number" name="floor" value="4" min="0" max="99" /></label>
            <label class="field"><span>Category</span><select name="category"><option>Standard</option><option selected>Deluxe</option><option>Suite</option><option>Executive</option></select></label>
            <label class="field"><span>Climate</span><select name="ac_type"><option value="ac" selected>AC</option><option value="non_ac">Non-AC</option></select></label>
            <label class="field"><span>Bed Type</span><select name="bed_type"><option value="king" selected>King</option><option value="queen">Queen</option><option value="twin">Twin</option></select></label>
            <label class="field"><span>Base Price (INR)</span><input type="number" name="base_price_inr" value="4800" min="500" step="100" required /></label>
            <label class="field"><span>Max Adults</span><input type="number" name="max_adults" value="2" min="1" max="8" /></label>
            <label class="field"><span>Max Children</span><input type="number" name="max_children" value="1" min="0" max="6" /></label>
            <label class="field"><span>Max Occupancy</span><input type="number" name="max_occupancy" value="3" min="1" max="12" /></label>
            <label class="field"><span>Bathroom</span><input name="bathroom_type" value="attached_rain_shower" /></label>
            <label class="field"><span>Smoking</span><select name="smoking_policy"><option value="non_smoking" selected>Non-Smoking</option><option value="smoking">Smoking</option></select></label>
            <label class="field"><span>Condition</span><select name="room_condition"><option value="clean_ready" selected>Clean &amp; Ready</option><option value="needs_cleaning">Needs Cleaning</option><option value="out_of_service">Out of Service</option></select></label>
            <div class="pms-check-row">
              <label><input type="checkbox" name="wifi" checked /> Wi-Fi</label>
              <label><input type="checkbox" name="television" checked /> TV</label>
              <label><input type="checkbox" name="balcony" /> Balcony</label>
              <label><input type="checkbox" name="accessible" /> Accessible</label>
              <label><input type="checkbox" name="room_service" checked /> Room Service</label>
            </div>
            <div class="field field-cta"><button type="submit" class="btn btn-primary btn-sm">Add Room</button></div>
          </form>
        </div>

        <div class="card panel">
          <div class="panel-header"><div><h3>Room Inventory (${rooms.length})</h3><p class="muted">Physical condition is tracked separately from date-range booking availability.</p></div></div>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Room</th><th>Category</th><th>AC / Bed</th><th>Occ.</th><th>Base Rate</th><th>Condition</th><th>Date Availability</th><th>Status</th><th>Action</th></tr></thead>
              <tbody>
                ${rooms
                  .map(
                    (r) => `<tr>
                    <td><strong>${esc(r.room_number)}</strong> (F${r.floor})</td>
                    <td>${esc(r.category)}</td>
                    <td>${r.ac_type === "ac" ? "AC" : "Non-AC"} · ${esc(r.bed_type)}</td>
                    <td>${r.max_adults}A/${r.max_children}C (Max ${r.max_occupancy})</td>
                    <td>${fmtMinorINR(r.base_price_minor)}</td>
                    <td><span class="badge ${r.room_condition === "clean_ready" ? "badge-success" : "badge-warning"}">${esc(r.room_condition)}</span></td>
                    <td><span class="badge ${r.available_for_dates ? "badge-success" : "badge-crimson"}">${r.available_for_dates ? "Available" : esc(r.availability_note)}</span></td>
                    <td>${r.is_active ? "Active" : "Inactive"}</td>
                    <td>${r.is_active ? `<button type="button" class="btn btn-ghost btn-sm btn-deact-room" data-id="${r.id}">Deactivate</button>` : "—"}</td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
      `;

      document.getElementById("owner-add-room-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const r = await api.ownerCreateRoom({
          hotel_code: hc,
          room_number: fd.get("room_number"),
          floor: Number(fd.get("floor")),
          category: fd.get("category"),
          ac_type: fd.get("ac_type"),
          bed_type: fd.get("bed_type"),
          max_adults: Number(fd.get("max_adults")),
          max_children: Number(fd.get("max_children")),
          max_occupancy: Number(fd.get("max_occupancy")),
          base_price_minor: Math.round(Number(fd.get("base_price_inr")) * 100),
          bathroom_type: fd.get("bathroom_type"),
          smoking_policy: fd.get("smoking_policy"),
          room_condition: fd.get("room_condition"),
          wifi: fd.get("wifi") === "on",
          television: fd.get("television") === "on",
          balcony: fd.get("balcony") === "on",
          accessible: fd.get("accessible") === "on",
          room_service: fd.get("room_service") === "on",
        });
        onToast(r.ok ? `Room ${fd.get("room_number")} created.` : r.data?.detail || "Failed to add room.", r.ok ? "ok" : "err");
        if (r.ok) renderSection("rooms");
      });

      host.querySelectorAll(".btn-deact-room").forEach((b) => {
        b.addEventListener("click", async () => {
          const r = await api.ownerDeactivateRoom(Number(b.dataset.id));
          onToast(r.ok ? "Room deactivated (history preserved)." : r.data?.detail || "Failed.", r.ok ? "ok" : "err");
          if (r.ok) renderSection("rooms");
        });
      });
      return;
    }

    if (section === "bookings" || section === "allocation") {
      const [bkRes, rmRes] = await Promise.all([api.ownerBookings(hc), api.ownerRooms(hc)]);
      const bookings = bkRes.ok ? bkRes.data.bookings || [] : [];
      const rooms = rmRes.ok ? (rmRes.data.rooms || []).filter((r) => r.is_active) : [];
      host.innerHTML = `
        <div class="card panel">
          <div class="panel-header">
            <div>
              <h3>${section === "allocation" ? "Room Allocation Console" : "Property Bookings"} (${bookings.length})</h3>
              <p class="muted">Transactional check-in inclusive / check-out exclusive overlap validation. Checkout automatically creates a housekeeping task.</p>
            </div>
          </div>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Ref</th><th>Guest</th><th>Stay Dates</th><th>Meal / Total</th><th>Room</th><th>Status</th><th>Actions</th></tr></thead>
              <tbody>
                ${bookings
                  .map(
                    (b) => `<tr>
                    <td><code>${esc(b.booking_ref)}</code></td>
                    <td>${esc(b.guest_name)}</td>
                    <td>${esc(b.check_in)} &rarr; ${esc(b.check_out)}</td>
                    <td>${esc(b.meal_plan_code)} · ${fmtMinorINR(b.total_minor)}</td>
                    <td>${b.room_number ? `<strong>Room ${esc(b.room_number)}</strong>` : '<span class="badge badge-warning">Unassigned</span>'}</td>
                    <td><span class="badge badge-info">${esc(b.status)}</span></td>
                    <td>
                      <div class="row-actions">
                        <button type="button" class="btn btn-ghost btn-sm btn-auto-alloc" data-id="${b.id}">Auto-Alloc</button>
                        <select class="manual-room-sel" data-id="${b.id}" style="font-size:0.74rem;padding:0.2rem;">
                          <option value="">Manual Room...</option>
                          ${rooms.map((r) => `<option value="${r.id}">Room ${esc(r.room_number)} (${esc(r.category)})</option>`).join("")}
                        </select>
                        <button type="button" class="btn btn-ghost btn-sm btn-bk-status" data-id="${b.id}" data-status="checked_in">Check-In</button>
                        <button type="button" class="btn btn-ghost btn-sm btn-bk-status" data-id="${b.id}" data-status="checked_out">Check-Out</button>
                        <button type="button" class="btn btn-ghost btn-sm btn-bk-status" data-id="${b.id}" data-status="cancelled">Cancel</button>
                      </div>
                    </td>
                  </tr>`
                  )
                  .join("") || `<tr><td colspan="7" class="muted">No bookings recorded for this property yet.</td></tr>`}
              </tbody>
            </table>
          </div>
        </div>
      `;
      host.querySelectorAll(".btn-auto-alloc").forEach((b) => {
        b.addEventListener("click", async () => {
          const r = await api.ownerAllocate({ booking_id: Number(b.dataset.id), allocation_mode: "auto" });
          onToast(r.ok ? `Allocated Room ${r.data.allocation.room_number}` : r.data?.detail || "Allocation failed.", r.ok ? "ok" : "err");
          if (r.ok) renderSection(section);
        });
      });
      host.querySelectorAll(".manual-room-sel").forEach((sel) => {
        sel.addEventListener("change", async () => {
          if (!sel.value) return;
          const r = await api.ownerAllocate({
            booking_id: Number(sel.dataset.id),
            room_id: Number(sel.value),
            allocation_mode: "manual",
          });
          onToast(r.ok ? `Assigned Room ${r.data.allocation.room_number}` : r.data?.detail || "Assignment failed.", r.ok ? "ok" : "err");
          renderSection(section);
        });
      });
      host.querySelectorAll(".btn-bk-status").forEach((b) => {
        b.addEventListener("click", async () => {
          const r = await api.ownerBookingStatus(Number(b.dataset.id), b.dataset.status);
          onToast(r.ok ? `Booking updated to ${b.dataset.status}.` : r.data?.detail || "Update failed.", r.ok ? "ok" : "err");
          if (r.ok) renderSection(section);
        });
      });
      return;
    }

    if (section === "calendar") {
      const res = await api.ownerCalendar(hc);
      const dates = res.ok ? res.data.dates || [] : [];
      const rows = res.ok ? res.data.rooms || [] : [];
      host.innerHTML = `
        <div class="card panel">
          <div class="panel-header"><div><h3>7-Day Room Availability Calendar</h3><p class="muted">Real-time room allocations and maintenance blocks.</p></div></div>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Room</th>${dates.map((d) => `<th>${esc(d.slice(5))}</th>`).join("")}</tr></thead>
              <tbody>
                ${rows
                  .map(
                    (r) => `<tr>
                    <td><strong>${esc(r.room_number)}</strong> · ${esc(r.category)}</td>
                    ${r.days
                      .map((c) => {
                        const cls =
                          c.state === "available"
                            ? "badge-success"
                            : c.state === "maintenance"
                            ? "badge-crimson"
                            : c.state === "occupied"
                            ? "badge-warning"
                            : "badge-info";
                        return `<td><span class="badge ${cls}">${esc(c.label)}</span></td>`;
                      })
                      .join("")}
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
      `;
      return;
    }

    if (section === "housekeeping") {
      const res = await api.ownerHousekeeping(hc);
      const tasks = res.ok ? res.data.tasks || [] : [];
      host.innerHTML = `
        <div class="card panel">
          <div class="panel-header"><div><h3>Housekeeping Tasks (${tasks.length})</h3><p class="muted">Post-checkout turnovers and authorized room inspections.</p></div></div>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Room</th><th>Type</th><th>Room Condition</th><th>Task Status</th><th>Notes</th><th>Action</th></tr></thead>
              <tbody>
                ${tasks
                  .map(
                    (t) => `<tr>
                    <td><strong>Room ${esc(t.room_number)}</strong> (F${t.floor})</td>
                    <td>${esc(t.task_type)}</td>
                    <td><span class="badge badge-neutral">${esc(t.room_condition)}</span></td>
                    <td><span class="badge ${t.status === "inspected" ? "badge-success" : "badge-warning"}">${esc(t.status)}</span></td>
                    <td style="white-space:normal;">${esc(t.notes)}</td>
                    <td>
                      <div class="row-actions">
                        <button type="button" class="btn btn-ghost btn-sm btn-hk" data-id="${t.id}" data-status="completed">Mark Cleaned</button>
                        <button type="button" class="btn btn-primary btn-sm btn-hk" data-id="${t.id}" data-status="inspected">Inspect &amp; Ready</button>
                      </div>
                    </td>
                  </tr>`
                  )
                  .join("") || `<tr><td colspan="6" class="muted">No housekeeping tasks pending. Check out a booking to generate a post-checkout task.</td></tr>`}
              </tbody>
            </table>
          </div>
        </div>
      `;
      host.querySelectorAll(".btn-hk").forEach((b) => {
        b.addEventListener("click", async () => {
          const r = await api.ownerUpdateHousekeeping(Number(b.dataset.id), { status: b.dataset.status });
          onToast(r.ok ? `Housekeeping updated to ${b.dataset.status}.` : r.data?.detail || "Failed.", r.ok ? "ok" : "err");
          if (r.ok) renderSection("housekeeping");
        });
      });
      return;
    }

    if (section === "maintenance") {
      const [mRes, rmRes] = await Promise.all([api.ownerMaintenance(hc), api.ownerRooms(hc)]);
      const reqs = mRes.ok ? mRes.data.requests || [] : [];
      const rooms = rmRes.ok ? (rmRes.data.rooms || []).filter((r) => r.is_active) : [];
      host.innerHTML = `
        <div class="card panel">
          <h3>Report Maintenance &amp; Room Block</h3>
          <form id="owner-maint-form" class="pms-form-grid">
            <label class="field"><span>Room</span><select name="room_id">${rooms.map((r) => `<option value="${r.id}">Room ${esc(r.room_number)} (${esc(r.category)})</option>`).join("")}</select></label>
            <label class="field"><span>Category</span><select name="category"><option value="air_conditioning">Air Conditioning</option><option value="electrical">Electrical</option><option value="plumbing">Plumbing</option><option value="cleaning">Cleaning</option><option value="furniture">Furniture</option><option value="bathroom">Bathroom</option><option value="internet">Internet</option><option value="other">Other</option></select></label>
            <label class="field"><span>Priority</span><select name="priority"><option value="low">Low</option><option value="medium" selected>Medium</option><option value="high">High</option><option value="urgent">Urgent</option></select></label>
            <label class="field"><span>Title</span><input name="title" required placeholder="e.g., AC compressor servicing" /></label>
            <label class="field"><span>Start Date</span><input type="date" name="start_date" value="2027-03-01" required /></label>
            <label class="field"><span>End Date</span><input type="date" name="end_date" value="2027-03-03" required /></label>
            <div class="pms-check-row"><label><input type="checkbox" name="block_room" checked /> Block room from booking allocation</label></div>
            <div class="field field-cta"><button type="submit" class="btn btn-primary btn-sm">Log Request</button></div>
          </form>
        </div>
        <div class="card panel">
          <h3>Maintenance Requests (${reqs.length})</h3>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Room</th><th>Category / Title</th><th>Dates</th><th>Priority</th><th>Status</th><th>Update</th></tr></thead>
              <tbody>
                ${reqs
                  .map(
                    (m) => `<tr>
                    <td>Room ${esc(m.room_number)}</td>
                    <td><strong>${esc(m.category)}</strong>: ${esc(m.title)}</td>
                    <td>${esc(m.start_date)} &rarr; ${esc(m.end_date)}</td>
                    <td><span class="badge badge-warning">${esc(m.priority)}</span></td>
                    <td><span class="badge ${m.status === "Resolved" ? "badge-success" : "badge-crimson"}">${esc(m.status)}</span></td>
                    <td>
                      <select class="maint-status-sel" data-id="${m.id}">
                        ${["Reported", "Assigned", "In Progress", "Inspection", "Resolved"]
                          .map((st) => `<option ${m.status === st ? "selected" : ""}>${st}</option>`)
                          .join("")}
                      </select>
                    </td>
                  </tr>`
                  )
                  .join("") || `<tr><td colspan="6" class="muted">No maintenance requests logged.</td></tr>`}
              </tbody>
            </table>
          </div>
        </div>
      `;
      document.getElementById("owner-maint-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const r = await api.ownerCreateMaintenance({
          hotel_code: hc,
          room_id: Number(fd.get("room_id")),
          category: fd.get("category"),
          title: fd.get("title"),
          priority: fd.get("priority"),
          start_date: fd.get("start_date"),
          end_date: fd.get("end_date"),
          block_room: fd.get("block_room") === "on",
        });
        onToast(r.ok ? "Maintenance logged & room blocked." : r.data?.detail || "Blocked by conflict.", r.ok ? "ok" : "err");
        if (r.ok) renderSection("maintenance");
      });
      host.querySelectorAll(".maint-status-sel").forEach((sel) => {
        sel.addEventListener("change", async () => {
          const r = await api.ownerUpdateMaintenance(Number(sel.dataset.id), { status: sel.value });
          onToast(r.ok ? `Maintenance marked ${sel.value}.` : r.data?.detail || "Failed.", r.ok ? "ok" : "err");
          if (r.ok) renderSection("maintenance");
        });
      });
      return;
    }

    if (section === "dining") {
      const res = await api.ownerDining(hc);
      const mps = res.ok ? res.data.meal_plans || [] : [];
      const diets = res.ok ? res.data.dietary_options || [] : [];
      host.innerHTML = `
        <div class="card panel">
          <h3>Meal Plans &amp; Per-Guest Pricing (Stored in Minor Units)</h3>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Code</th><th>Plan</th><th>Breakfast</th><th>Lunch</th><th>Dinner</th><th>Hours</th><th>Room Service</th></tr></thead>
              <tbody>
                ${mps
                  .map(
                    (m) => `<tr>
                    <td><code>${esc(m.plan_code)}</code></td>
                    <td><strong>${esc(m.plan_name)}</strong></td>
                    <td>${fmtMinorINR(m.breakfast_price_minor)}</td>
                    <td>${fmtMinorINR(m.lunch_price_minor)}</td>
                    <td>${fmtMinorINR(m.dinner_price_minor)}</td>
                    <td>${esc(m.restaurant_hours)}</td>
                    <td>${m.room_service_available ? "Available" : "No"}</td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
          <form id="owner-mp-form" class="pms-form-grid" style="margin-top:0.85rem;">
            <label class="field"><span>Plan</span><select name="plan_code"><option value="RO">RO · Room Only</option><option value="BB" selected>BB · Breakfast Included</option><option value="HB">HB · Half Board</option><option value="FB">FB · Full Board</option></select></label>
            <label class="field"><span>Name</span><input name="plan_name" value="Breakfast Included" required /></label>
            <label class="field"><span>Breakfast (INR)</span><input type="number" name="breakfast" value="450" min="0" /></label>
            <label class="field"><span>Lunch (INR)</span><input type="number" name="lunch" value="650" min="0" /></label>
            <label class="field"><span>Dinner (INR)</span><input type="number" name="dinner" value="750" min="0" /></label>
            <label class="field"><span>Restaurant Hours</span><input name="hours" value="07:00 - 23:00" /></label>
            <div class="field field-cta"><button type="submit" class="btn btn-primary btn-sm">Update Meal Plan</button></div>
          </form>
        </div>

        <div class="card panel">
          <h3>Dietary Options (Separate from Meal Plan Inclusion)</h3>
          <div class="chips-row" style="margin-bottom:0.8rem;">
            ${diets
              .map(
                (d) =>
                  `<span class="badge ${d.is_available ? "badge-success" : "badge-neutral"}">${esc(d.label)} (${d.is_available ? "Available" : "Unavailable"})</span>`
              )
              .join("")}
          </div>
          <form id="owner-diet-form" class="pms-form-grid">
            <label class="field"><span>Dietary Type</span><select name="diet_type"><option value="vegetarian">Vegetarian</option><option value="non_vegetarian">Non-Vegetarian</option><option value="vegan">Vegan</option><option value="jain">Jain</option><option value="other">Other</option></select></label>
            <label class="field"><span>Label</span><input name="label" value="Vegetarian Kitchen" required /></label>
            <label class="field"><span>Notes</span><input name="notes" placeholder="Kitchen details..." /></label>
            <div class="pms-check-row"><label><input type="checkbox" name="is_available" checked /> Currently Available</label></div>
            <div class="field field-cta"><button type="submit" class="btn btn-primary btn-sm">Save Dietary Option</button></div>
          </form>
        </div>
      `;
      document.getElementById("owner-mp-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const r = await api.ownerUpsertMealPlan({
          hotel_code: hc,
          plan_code: fd.get("plan_code"),
          plan_name: fd.get("plan_name"),
          breakfast_price_minor: Math.round(Number(fd.get("breakfast")) * 100),
          lunch_price_minor: Math.round(Number(fd.get("lunch")) * 100),
          dinner_price_minor: Math.round(Number(fd.get("dinner")) * 100),
          restaurant_hours: fd.get("hours"),
        });
        onToast(r.ok ? "Meal plan saved." : r.data?.detail || "Failed.", r.ok ? "ok" : "err");
        if (r.ok) renderSection("dining");
      });
      document.getElementById("owner-diet-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const r = await api.ownerUpsertDietary({
          hotel_code: hc,
          diet_type: fd.get("diet_type"),
          label: fd.get("label"),
          notes: fd.get("notes"),
          is_available: fd.get("is_available") === "on",
        });
        onToast(r.ok ? "Dietary option saved." : r.data?.detail || "Failed.", r.ok ? "ok" : "err");
        if (r.ok) renderSection("dining");
      });
      return;
    }

    if (section === "pricing") {
      const [res, rulesRes] = await Promise.all([api.ownerPricing(hc), api.ownerPricingRules(hc)]);
      const plans = res.ok ? res.data.rate_plans || [] : [];
      const rts = res.ok ? res.data.room_types || [] : [];
      const rule = rulesRes.ok ? rulesRes.data.active_rule || {} : {};
      const bands = rule.child_age_bands || [];
      const bandMid = bands.find((b) => b.min_age >= 6 && b.max_age <= 12) || { charge_minor: 65000 };
      const bandTeen = bands.find((b) => b.min_age >= 12) || { charge_minor: 100000 };

      host.innerHTML = `
        <div class="card panel">
          <div class="panel-header">
            <div>
              <h3>Occupancy, Extra-Adult &amp; Child-Age Pricing Rules</h3>
              <p class="muted">Server-authoritative minor-unit rules applied automatically to dynamic occupancy quotes.</p>
            </div>
            <span class="badge badge-info">${esc(rule.source || "property_default")}</span>
          </div>
          <form id="owner-occ-rule-form" class="pms-form-grid">
            <label class="field"><span>Included Adults / Room</span><input type="number" name="included_adults" min="1" max="10" value="${rule.included_adults ?? 2}" required /></label>
            <label class="field"><span>Max Adults / Room</span><input type="number" name="max_adults" min="1" max="12" value="${rule.max_adults ?? 4}" required /></label>
            <label class="field"><span>Max Children / Room</span><input type="number" name="max_children" min="0" max="8" value="${rule.max_children ?? 2}" required /></label>
            <label class="field"><span>Total Room Capacity</span><input type="number" name="max_occupancy" min="1" max="16" value="${rule.max_occupancy ?? 5}" required /></label>
            <label class="field"><span>Extra Adult / Night (INR)</span><input type="number" name="extra_adult_inr" min="0" value="${Math.round((rule.extra_adult_charge_minor ?? 120000) / 100)}" required /></label>
            <label class="field"><span>Complimentary Child Max Age</span><input type="number" name="comp_child_age" min="0" max="17" value="${rule.complimentary_child_max_age ?? 5}" required /></label>
            <label class="field"><span>Child (6–11y) / Night (INR)</span><input type="number" name="child_mid_inr" min="0" value="${Math.round((bandMid.charge_minor ?? 65000) / 100)}" required /></label>
            <label class="field"><span>Teen (12–17y) / Night (INR)</span><input type="number" name="child_teen_inr" min="0" value="${Math.round((bandTeen.charge_minor ?? 100000) / 100)}" required /></label>
            <label class="field"><span>Extra Bed / Night (INR)</span><input type="number" name="extra_bed_inr" min="0" value="${Math.round((rule.extra_bed_rate_minor ?? 90000) / 100)}" required /></label>
            <label class="field"><span>Tax Rate (%)</span><input type="number" name="tax_pct" min="0" max="30" step="0.5" value="${((rule.tax_rate_bps ?? 1200) / 100).toFixed(1)}" required /></label>
            <div class="pms-check-row">
              <label><input type="checkbox" name="extra_bed_available" ${rule.extra_bed_available !== false ? "checked" : ""} /> Extra Beds Available</label>
            </div>
            <div class="field field-cta"><button type="submit" class="btn btn-primary btn-sm">Save Occupancy Rules</button></div>
          </form>
        </div>

        <div class="card panel">
          <h3>Rate Plans (${plans.length})</h3>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Name</th><th>Room Type</th><th>Meal Plan</th><th>Policy</th><th>Payment</th><th>Tax</th></tr></thead>
              <tbody>
                ${plans
                  .map(
                    (p) => `<tr>
                    <td><strong>${esc(p.name)}</strong></td>
                    <td>${esc(p.room_type_name || "All")}</td>
                    <td>${esc(p.meal_plan_code)}</td>
                    <td>${p.refundable ? `Free Cancel (${p.cancel_deadline_hrs}h)` : "Non-Refundable"}</td>
                    <td>${esc(p.payment_terms)}</td>
                    <td>${(p.tax_rate_bps / 100).toFixed(1)}%</td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
          <form id="owner-rp-form" class="pms-form-grid" style="margin-top:0.85rem;">
            <label class="field"><span>Rate Plan Name</span><input name="name" required placeholder="e.g., Weekend Saver" /></label>
            <label class="field"><span>Room Type</span><select name="room_type_id">${rts.map((t) => `<option value="${t.id}">${esc(t.name)}</option>`).join("")}</select></label>
            <label class="field"><span>Meal Plan</span><select name="meal_plan_code"><option value="RO">Room Only</option><option value="BB" selected>Breakfast Included</option><option value="HB">Half Board</option><option value="FB">Full Board</option></select></label>
            <label class="field"><span>Payment Terms</span><select name="payment_terms"><option value="pay_now">Pay Now</option><option value="pay_at_hotel">Pay at Hotel</option></select></label>
            <div class="field field-cta"><button type="submit" class="btn btn-primary btn-sm">Add Rate Plan</button></div>
          </form>
        </div>
      `;
      document.getElementById("owner-occ-rule-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const compAge = Number(fd.get("comp_child_age"));
        const r = await api.ownerUpdatePricingRule({
          hotel_code: hc,
          category: "DEFAULT",
          included_adults: Number(fd.get("included_adults")),
          max_adults: Number(fd.get("max_adults")),
          max_children: Number(fd.get("max_children")),
          max_occupancy: Number(fd.get("max_occupancy")),
          extra_adult_charge_minor: Math.round(Number(fd.get("extra_adult_inr")) * 100),
          complimentary_child_max_age: compAge,
          child_age_bands: [
            { min_age: 0, max_age: compAge, charge_minor: 0, label: `Complimentary (0-${compAge} yrs)` },
            { min_age: Math.min(17, compAge + 1), max_age: 11, charge_minor: Math.round(Number(fd.get("child_mid_inr")) * 100), label: "Child Rate" },
            { min_age: 12, max_age: 17, charge_minor: Math.round(Number(fd.get("child_teen_inr")) * 100), label: "Teen Rate" },
          ],
          extra_bed_available: fd.get("extra_bed_available") === "on",
          extra_bed_rate_minor: Math.round(Number(fd.get("extra_bed_inr")) * 100),
          tax_rate_bps: Math.round(Number(fd.get("tax_pct")) * 100),
        });
        onToast(r.ok ? "Occupancy pricing rules saved." : r.data?.detail || "Save failed.", r.ok ? "ok" : "err");
        if (r.ok) renderSection("pricing");
      });
      document.getElementById("owner-rp-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const r = await api.ownerCreateRatePlan({
          hotel_code: hc,
          room_type_id: fd.get("room_type_id") ? Number(fd.get("room_type_id")) : null,
          name: fd.get("name"),
          meal_plan_code: fd.get("meal_plan_code"),
          payment_terms: fd.get("payment_terms"),
        });
        onToast(r.ok ? "Rate plan created." : r.data?.detail || "Failed.", r.ok ? "ok" : "err");
        if (r.ok) renderSection("pricing");
      });
      return;
    }

    if (section === "reviews") {
      const res = await api.ownerReviews(hc);
      const reviews = res.ok ? res.data.reviews || [] : [];
      host.innerHTML = `
        <div class="card panel">
          <h3>Verified Guest Reviews (${reviews.length})</h3>
          <p class="muted">Guest ratings are immutable. Owners can publish official responses below.</p>
          <div class="reviews-stack">
            ${reviews
              .map(
                (rv) => `
              <article class="elevated-box review-card">
                <div class="review-head">
                  <strong>${esc(rv.guest_name)}</strong> · <code>${esc(rv.booking_ref)}</code>
                  <span class="badge badge-warning">${rv.overall_rating} / 5</span>
                </div>
                <div class="chips-row" style="margin:0.4rem 0;">
                  <span class="chip">Cleanliness ${rv.cleanliness}/5</span>
                  <span class="chip">Staff ${rv.staff}/5</span>
                  <span class="chip">Food ${rv.food}/5</span>
                  <span class="chip">Comfort ${rv.comfort}/5</span>
                  <span class="chip">Location ${rv.location}/5</span>
                  <span class="chip">Value ${rv.value_for_money}/5</span>
                </div>
                <p style="margin:0.4rem 0;">${rv.comment || "<em class='muted'>No written comment</em>"}</p>
                ${
                  rv.response_text
                    ? `<div class="owner-reply-box"><strong>Owner Response:</strong> ${rv.response_text}</div>`
                    : ""
                }
                <form class="owner-reply-form" data-id="${rv.id}" style="display:flex;gap:0.5rem;margin-top:0.5rem;">
                  <input type="text" name="response_text" placeholder="Write owner response..." value="${esc(rv.response_text || "")}" required style="flex:1;" />
                  <button type="submit" class="btn btn-primary btn-sm">Save Response</button>
                </form>
              </article>`
              )
              .join("") || `<p class="muted">No verified guest reviews submitted yet for this property.</p>`}
          </div>
        </div>
      `;
      host.querySelectorAll(".owner-reply-form").forEach((form) => {
        form.addEventListener("submit", async (e) => {
          e.preventDefault();
          const fd = new FormData(form);
          const r = await api.ownerRespondReview(Number(form.dataset.id), String(fd.get("response_text")));
          onToast(r.ok ? "Owner response saved." : r.data?.detail || "Failed.", r.ok ? "ok" : "err");
          if (r.ok) renderSection("reviews");
        });
      });
      return;
    }

    if (section === "reports") {
      const res = await api.ownerReports(hc);
      const data = res.ok ? res.data : {};
      host.innerHTML = `
        <div class="ops-two-col">
          <div class="card panel">
            <h3>Bookings by Status</h3>
            <table class="data-table">
              <thead><tr><th>Status</th><th>Count</th><th>Recorded Value</th></tr></thead>
              <tbody>
                ${(data.bookings_by_status || [])
                  .map((r) => `<tr><td>${esc(r.status)}</td><td>${r.booking_count}</td><td>${fmtMinorINR(r.total_minor)}</td></tr>`)
                  .join("") || `<tr><td colspan="3" class="muted">No data yet.</td></tr>`}
              </tbody>
            </table>
          </div>
          <div class="card panel">
            <h3>Meal Plan Revenue</h3>
            <table class="data-table">
              <thead><tr><th>Meal Plan</th><th>Bookings</th><th>Meal Charges</th></tr></thead>
              <tbody>
                ${(data.meal_plan_revenue || [])
                  .map((r) => `<tr><td>${esc(r.meal_plan_code)}</td><td>${r.booking_count}</td><td>${fmtMinorINR(r.meal_minor)}</td></tr>`)
                  .join("") || `<tr><td colspan="3" class="muted">No data yet.</td></tr>`}
              </tbody>
            </table>
          </div>
        </div>
      `;
      return;
    }

    if (section === "settings") {
      const u = state.currentUser || {};
      host.innerHTML = `
        <div class="card panel">
          <h3>Owner Account Settings</h3>
          <div class="kv-list">
            <div><span>Name</span><strong>${esc(u.full_name || "—")}</strong></div>
            <div><span>Email</span><code>${esc(u.email || "—")}</code></div>
            <div><span>Status</span><span class="badge badge-success">${esc(u.account_status || "active")}</span></div>
            <div><span>Approved Properties</span><strong>${state.properties.length}</strong></div>
          </div>
        </div>
      `;
    }
  }

  function init() {
    document.getElementById("owner-property-select")?.addEventListener("change", (e) => {
      state.selectedHotelCode = e.target.value;
      renderSection(state.activeSection);
    });
  }

  return { init, setUser, renderSection };
}
