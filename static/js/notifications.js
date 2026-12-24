/**
 * Notification Centre Drawer & Bell Controller (Milestone 3.5D).
 * Supports unread badge, mark as read, mark all as read, notification preferences,
 * quiet hours, and opt-in browser notifications with in-app fallback.
 */

import { api } from "./api-client.js";

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function createNotificationController({ onToast }) {
  let currentUser = null;
  let browserNotifyAllowed = false;

  function updateBellBadge(unreadCount) {
    const badge = document.getElementById("notif-unread-badge");
    const btn = document.getElementById("btn-notif-bell");
    if (!badge || !btn) return;
    btn.hidden = !currentUser;
    badge.hidden = !unreadCount;
    badge.textContent = unreadCount > 99 ? "99+" : String(unreadCount);
  }

  function notifyBrowserIfAllowed(title, body) {
    if (
      browserNotifyAllowed &&
      typeof window.Notification !== "undefined" &&
      window.Notification.permission === "granted"
    ) {
      try {
        new window.Notification(title, { body });
      } catch {
        // Fallback already shown in-app
      }
    }
  }

  async function refreshCount() {
    if (!currentUser) {
      updateBellBadge(0);
      return;
    }
    const res = await api.getNotifications();
    if (res.ok) {
      updateBellBadge(res.data.unread_count || 0);
    }
  }

  async function renderDrawer() {
    const body = document.getElementById("notif-drawer-body");
    if (!body || !currentUser) return;
    body.innerHTML = `<div class="skeleton-card" aria-hidden="true"></div>`;

    const [listRes, prefRes] = await Promise.all([
      api.getNotifications(),
      api.getNotificationPreferences(),
    ]);
    const items = listRes.ok ? listRes.data.notifications || [] : [];
    const unread = listRes.ok ? listRes.data.unread_count || 0 : 0;
    const pref = prefRes.ok ? prefRes.data.preferences || {} : {};
    browserNotifyAllowed = Boolean(pref.browser_push_enabled);
    updateBellBadge(unread);

    body.innerHTML = `
      <div class="row-actions" style="justify-content:space-between;margin-bottom:0.75rem;">
        <span class="muted">${unread} unread of ${items.length}</span>
        <button type="button" id="btn-notif-read-all" class="btn btn-ghost btn-sm" ${unread === 0 ? "disabled" : ""}>Mark All as Read</button>
      </div>

      <div class="timeline-list" style="margin-bottom:1rem;">
        ${items
          .map(
            (n) => `
          <div class="timeline-item ${n.is_read ? "" : "ev-ok"}">
            <div class="timeline-head">
              <strong>${esc(n.title)}</strong>
              <span>${esc((n.created_at || "").slice(0, 16))}</span>
            </div>
            <p class="muted" style="margin:0.2rem 0 0.4rem;">${esc(n.message)}</p>
            ${
              n.is_read
                ? `<span class="badge badge-neutral">Read</span>`
                : `<button type="button" class="btn btn-ghost btn-sm btn-nd-read" data-id="${n.id}">Mark Read</button>`
            }
          </div>`
          )
          .join("") || `<p class="muted">No notifications yet.</p>`}
      </div>

      <details class="admin-dev-tools">
        <summary>Notification Preferences &amp; Quiet Hours</summary>
        <form id="notif-pref-form" class="dev-tools-body" style="display:flex;flex-direction:column;gap:0.55rem;">
          <label class="filter-toggle"><input type="checkbox" name="booking_alerts" ${pref.booking_alerts !== false ? "checked" : ""} /> <span>Booking Confirmations &amp; Cancellations</span></label>
          <label class="filter-toggle"><input type="checkbox" name="price_alerts" ${pref.price_alerts !== false ? "checked" : ""} /> <span>Revised-Price Consent Alerts</span></label>
          <label class="filter-toggle"><input type="checkbox" name="checkin_reminders" ${pref.checkin_reminders !== false ? "checked" : ""} /> <span>Check-In &amp; Check-Out Reminders</span></label>
          <label class="filter-toggle"><input type="checkbox" name="travel_alerts" ${pref.travel_alerts !== false ? "checked" : ""} /> <span>Travel Assistant Proximity Alerts</span></label>
          <label class="filter-toggle"><input type="checkbox" name="owner_alerts" ${pref.owner_alerts !== false ? "checked" : ""} /> <span>Property Owner &amp; Maintenance Updates</span></label>
          <label class="filter-toggle"><input type="checkbox" name="review_reminders" ${pref.review_reminders !== false ? "checked" : ""} /> <span>Post-Stay Review Reminders</span></label>
          <label class="filter-toggle"><input type="checkbox" name="quiet_hours_enabled" ${pref.quiet_hours_enabled ? "checked" : ""} /> <span>Enable Quiet Hours</span></label>
          <div class="corridor-row-2">
            <label class="field"><span>Quiet Start</span><input type="time" name="quiet_start" value="${esc(pref.quiet_start || "22:00")}" /></label>
            <label class="field"><span>Quiet End</span><input type="time" name="quiet_end" value="${esc(pref.quiet_end || "07:00")}" /></label>
          </div>
          <div class="row-actions" style="margin-top:0.3rem;">
            <button type="button" id="btn-enable-browser-notif" class="btn btn-ghost btn-sm">Request Browser Alerts</button>
            <button type="submit" class="btn btn-primary btn-sm">Save Preferences</button>
          </div>
        </form>
      </details>
    `;

    document.getElementById("btn-notif-read-all")?.addEventListener("click", async () => {
      await api.markAllNotificationsRead();
      onToast("All notifications marked as read.", "ok");
      renderDrawer();
    });

    body.querySelectorAll(".btn-nd-read").forEach((b) => {
      b.addEventListener("click", async () => {
        await api.markNotificationRead(Number(b.dataset.id));
        renderDrawer();
      });
    });

    document.getElementById("btn-enable-browser-notif")?.addEventListener("click", async () => {
      if (typeof window.Notification === "undefined") {
        onToast("Browser notifications unavailable; using in-app notifications.", "warn");
        return;
      }
      const perm = await window.Notification.requestPermission();
      browserNotifyAllowed = perm === "granted";
      onToast(
        browserNotifyAllowed ? "Browser notifications enabled." : "Permission declined; continuing with in-app alerts.",
        browserNotifyAllowed ? "ok" : "warn"
      );
    });

    document.getElementById("notif-pref-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const r = await api.updateNotificationPreferences({
        booking_alerts: fd.get("booking_alerts") === "on",
        price_alerts: fd.get("price_alerts") === "on",
        checkin_reminders: fd.get("checkin_reminders") === "on",
        travel_alerts: fd.get("travel_alerts") === "on",
        owner_alerts: fd.get("owner_alerts") === "on",
        review_reminders: fd.get("review_reminders") === "on",
        browser_push_enabled: browserNotifyAllowed,
        quiet_hours_enabled: fd.get("quiet_hours_enabled") === "on",
        quiet_start: String(fd.get("quiet_start") || "22:00"),
        quiet_end: String(fd.get("quiet_end") || "07:00"),
      });
      onToast(r.ok ? "Notification preferences saved." : r.data?.detail || "Save failed.", r.ok ? "ok" : "err");
    });
  }

  function openDrawer() {
    if (!currentUser) return;
    document.getElementById("notif-backdrop").hidden = false;
    const dr = document.getElementById("notif-drawer");
    dr.setAttribute("aria-hidden", "false");
    requestAnimationFrame(() => dr.classList.add("open"));
    renderDrawer();
  }

  function closeDrawer() {
    const dr = document.getElementById("notif-drawer");
    dr.classList.remove("open");
    dr.setAttribute("aria-hidden", "true");
    document.getElementById("notif-backdrop").hidden = true;
  }

  function init() {
    document.getElementById("btn-notif-bell")?.addEventListener("click", openDrawer);
    document.getElementById("btn-close-notif")?.addEventListener("click", closeDrawer);
    document.getElementById("notif-backdrop")?.addEventListener("click", closeDrawer);
  }

  function setUser(user) {
    currentUser = user;
    if (!user) closeDrawer();
    refreshCount();
  }

  return { init, setUser, refreshCount, openDrawer, notifyBrowserIfAllowed };
}
