/**
 * Admin Governance Extension Module (Milestone 3.3E).
 * Extends the existing Administration view with User Approvals, Admin/Exec Provisioning,
 * Property Approvals & Owner Assignments, Booking Oversight, Maintenance Overview,
 * Review Moderation, and SQLite Audit History.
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

export function createAdminGovController({ onToast }) {
  let activeTab = "users";

  async function renderTab(tab = activeTab) {
    activeTab = tab;
    const host = document.getElementById("admin-gov-content");
    if (!host) return;
    host.innerHTML = `<div class="skeleton-card" aria-hidden="true"></div>`;

    if (tab === "users") {
      const res = await api.adminUsers();
      if (!res.ok) {
        host.innerHTML = `<p class="muted">Sign in as Administrator to manage users (${res.status}).</p>`;
        return;
      }
      const users = res.data.users || [];
      host.innerHTML = `
        <form id="admin-provision-form" class="pms-form-grid" style="margin-bottom:0.9rem;">
          <label class="field"><span>Email</span><input type="email" name="email" required placeholder="new.exec@routeiq.local" /></label>
          <label class="field"><span>Full Name</span><input name="full_name" required placeholder="Full Name" /></label>
          <label class="field"><span>Temporary Password</span><input type="password" name="password" minlength="8" required placeholder="Min 8 chars" /></label>
          <label class="field"><span>Role</span><select name="role"><option value="hotel_owner">Hotel Owner</option><option value="travel_agent">Travel Agent</option><option value="executive">Executive</option><option value="admin">Administrator</option><option value="guest">Guest</option></select></label>
          <div class="field field-cta"><button type="submit" class="btn btn-primary btn-sm">Provision Account</button></div>
        </form>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>ID</th><th>User</th><th>Roles</th><th>Status</th><th>Action</th></tr></thead>
            <tbody>
              ${users
                .map(
                  (u) => `<tr>
                  <td>#${u.id}</td>
                  <td><strong>${esc(u.full_name)}</strong><br/><span class="muted">${esc(u.email)}</span></td>
                  <td>${esc((u.roles || []).join(", "))}</td>
                  <td><span class="badge ${u.account_status === "active" ? "badge-success" : u.account_status === "pending_approval" ? "badge-warning" : "badge-crimson"}">${esc(u.account_status)}</span></td>
                  <td>
                    <div class="row-actions">
                      <button type="button" class="btn btn-ghost btn-sm btn-u-st" data-id="${u.id}" data-st="active">Approve/Activate</button>
                      <button type="button" class="btn btn-ghost btn-sm btn-u-st" data-id="${u.id}" data-st="suspended">Suspend</button>
                    </div>
                  </td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      `;
      document.getElementById("admin-provision-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const r = await api.adminProvisionUser({
          email: String(fd.get("email")),
          full_name: String(fd.get("full_name")),
          password: String(fd.get("password")),
          role: String(fd.get("role")),
        });
        onToast(r.ok ? `Provisioned ${fd.get("email")}` : r.data?.detail || "Failed.", r.ok ? "ok" : "err");
        if (r.ok) renderTab("users");
      });
      host.querySelectorAll(".btn-u-st").forEach((b) =>
        b.addEventListener("click", async () => {
          const r = await api.adminUserStatus(Number(b.dataset.id), b.dataset.st);
          onToast(r.ok ? `User status updated to ${b.dataset.st}.` : r.data?.detail || "Failed.", r.ok ? "ok" : "err");
          if (r.ok) renderTab("users");
        })
      );
      return;
    }

    if (tab === "properties") {
      const [pRes, uRes] = await Promise.all([api.adminProperties(), api.adminUsers()]);
      if (!pRes.ok) {
        host.innerHTML = `<p class="muted">Admin sign-in required (${pRes.status}).</p>`;
        return;
      }
      const props = pRes.data.properties || [];
      const assigns = pRes.data.assignments || [];
      const owners = (uRes.ok ? uRes.data.users || [] : []).filter((u) => (u.roles || []).includes("hotel_owner"));
      host.innerHTML = `
        <form id="admin-assign-form" class="pms-form-grid" style="margin-bottom:0.9rem;">
          <label class="field"><span>Owner Account</span><select name="user_id">${owners.map((o) => `<option value="${o.id}">${esc(o.full_name)} (${esc(o.email)})</option>`).join("")}</select></label>
          <label class="field"><span>Synthetic Property</span><select name="hotel_code">${props.filter((p) => p.data_source === "SYNTHETIC").map((p) => `<option value="${esc(p.hotel_code)}">${esc(p.hotel_name)} (${esc(p.city_name)})</option>`).join("")}</select></label>
          <div class="field field-cta"><button type="submit" class="btn btn-primary btn-sm">Assign Owner</button></div>
        </form>
        <div class="table-wrap" style="margin-bottom:0.85rem;">
          <table class="data-table">
            <thead><tr><th>Property</th><th>City</th><th>Rooms</th><th>Approval</th><th>Action</th></tr></thead>
            <tbody>
              ${props
                .slice(0, 20)
                .map(
                  (p) => `<tr>
                  <td><strong>${esc(p.hotel_name)}</strong> (${esc(p.hotel_code)})</td>
                  <td>${esc(p.city_name)}</td>
                  <td>${p.active_rooms}</td>
                  <td><span class="badge ${p.approval_status === "approved" ? "badge-success" : "badge-warning"}">${esc(p.approval_status)}</span></td>
                  <td><button type="button" class="btn btn-ghost btn-sm btn-prop-app" data-code="${esc(p.hotel_code)}">Approve</button></td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
        <h4 style="margin:0.5rem 0;">Active Owner Assignments (${assigns.length})</h4>
        <div class="chips-row">${assigns.map((a) => `<span class="chip">${esc(a.owner_email)} &rarr; ${esc(a.hotel_name)} (${esc(a.approval_status)})</span>`).join("")}</div>
      `;
      document.getElementById("admin-assign-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const r = await api.adminAssignOwner({
          user_id: Number(fd.get("user_id")),
          hotel_code: String(fd.get("hotel_code")),
          approval_status: "approved",
        });
        onToast(r.ok ? "Owner assigned to property." : r.data?.detail || "Failed.", r.ok ? "ok" : "err");
        if (r.ok) renderTab("properties");
      });
      host.querySelectorAll(".btn-prop-app").forEach((b) =>
        b.addEventListener("click", async () => {
          const r = await api.adminApproveProperty(b.dataset.code, "approved");
          onToast(r.ok ? "Property approved." : r.data?.detail || "Failed.", r.ok ? "ok" : "err");
          if (r.ok) renderTab("properties");
        })
      );
      return;
    }

    if (tab === "bookings") {
      const res = await api.adminBookings();
      const rows = res.ok ? res.data.bookings || [] : [];
      host.innerHTML = `
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Ref</th><th>Hotel</th><th>Guest</th><th>Dates</th><th>Total</th><th>Status</th></tr></thead>
            <tbody>
              ${rows
                .map(
                  (b) => `<tr><td><code>${esc(b.booking_ref)}</code></td><td>${esc(b.hotel_name)}</td><td>${esc(b.guest_name)}</td><td>${esc(b.check_in)} &rarr; ${esc(b.check_out)}</td><td>${fmtMinorINR(b.total_minor)}</td><td><span class="badge badge-info">${esc(b.status)}</span></td></tr>`
                )
                .join("") || `<tr><td colspan="6" class="muted">No database bookings yet.</td></tr>`}
            </tbody>
          </table>
        </div>
      `;
      return;
    }

    if (tab === "maintenance") {
      const res = await api.adminMaintenance();
      const rows = res.ok ? res.data.maintenance || [] : [];
      host.innerHTML = `
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Property</th><th>Room</th><th>Category</th><th>Title</th><th>Dates</th><th>Status</th></tr></thead>
            <tbody>
              ${rows
                .map(
                  (m) => `<tr><td>${esc(m.hotel_name)}</td><td>Room ${esc(m.room_number)}</td><td>${esc(m.category)}</td><td>${esc(m.title)}</td><td>${esc(m.start_date)} &rarr; ${esc(m.end_date)}</td><td><span class="badge badge-warning">${esc(m.status)}</span></td></tr>`
                )
                .join("") || `<tr><td colspan="6" class="muted">No maintenance requests across properties.</td></tr>`}
            </tbody>
          </table>
        </div>
      `;
      return;
    }

    if (tab === "reviews") {
      const res = await api.adminReviews();
      const rows = res.ok ? res.data.reviews || [] : [];
      host.innerHTML = `
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Hotel</th><th>Guest</th><th>Rating</th><th>Comment</th><th>Status</th><th>Moderate</th></tr></thead>
            <tbody>
              ${rows
                .map(
                  (rv) => `<tr>
                  <td>${esc(rv.hotel_name)}</td>
                  <td>${esc(rv.guest_email)}</td>
                  <td>${rv.overall_rating} / 5</td>
                  <td style="white-space:normal;">${rv.comment || "—"}</td>
                  <td><span class="badge badge-info">${esc(rv.moderation_status)}</span></td>
                  <td>
                    <div class="row-actions">
                      <button type="button" class="btn btn-ghost btn-sm btn-mod" data-id="${rv.id}" data-st="approved">Approve</button>
                      <button type="button" class="btn btn-ghost btn-sm btn-mod" data-id="${rv.id}" data-st="flagged">Flag</button>
                      <button type="button" class="btn btn-ghost btn-sm btn-mod" data-id="${rv.id}" data-st="hidden">Hide</button>
                    </div>
                  </td>
                </tr>`
                )
                .join("") || `<tr><td colspan="6" class="muted">No reviews to moderate yet.</td></tr>`}
            </tbody>
          </table>
        </div>
      `;
      host.querySelectorAll(".btn-mod").forEach((b) =>
        b.addEventListener("click", async () => {
          const r = await api.adminModerateReview(Number(b.dataset.id), b.dataset.st);
          onToast(r.ok ? `Review marked ${b.dataset.st}.` : r.data?.detail || "Failed.", r.ok ? "ok" : "err");
          if (r.ok) renderTab("reviews");
        })
      );
      return;
    }

    if (tab === "audit") {
      const res = await api.adminAuditLogs();
      const logs = res.ok ? res.data.audit_logs || [] : [];
      host.innerHTML = `
        <div class="timeline-list">
          ${logs
            .map(
              (l) => `
            <div class="timeline-item">
              <div class="timeline-head"><strong>${esc(l.action)}</strong><span>${esc(l.actor_role)} · ${esc(l.resource_type)}:${esc(l.resource_id)} · ${esc(l.created_at.slice(0, 19))}</span></div>
              <div class="muted">${esc(l.details_json)}</div>
            </div>`
            )
            .join("") || `<p class="muted">No audit history recorded yet.</p>`}
        </div>
      `;
    }
  }

  function init() {
    document.querySelectorAll(".gov-tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".gov-tab-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        renderTab(btn.dataset.gov);
      });
    });
  }

  return { init, refresh: () => renderTab(activeTab) };
}
