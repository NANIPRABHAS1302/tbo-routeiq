/**
 * Authentication Modal & Role-Based Navigation Controller (Milestone 3.3B).
 * Manages Sign In, Public Guest / Pending Agent & Owner Registration,
 * Session Profile, Logout, and authorized sidebar menus.
 */

import { api, setCsrfToken } from "./api-client.js";

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const ROLE_DISPLAY = {
  guest: "Guest",
  travel_agent: "Travel Agent",
  hotel_owner: "Hotel Owner",
  admin: "Administrator",
  executive: "Executive",
};

export const ROLE_NAV_MENUS = {
  anonymous: [
    { view: "b2c", label: "Explore Hotels", dot: "dot-success" },
    { view: "corridor", label: "Route Planner", dot: "dot-crimson" },
  ],
  guest: [
    { view: "guest", section: "home", label: "Home", dot: "dot-info" },
    { view: "b2c", label: "Explore Hotels", dot: "dot-success" },
    { view: "corridor", label: "Route Planner", dot: "dot-crimson" },
    { view: "guest", section: "saved", label: "Saved Hotels", dot: "dot-warning" },
    { view: "guest", section: "bookings", label: "My Bookings", dot: "dot-success" },
    { view: "guest", section: "reviews", label: "My Reviews", dot: "dot-warning" },
    { view: "guest", section: "notifications", label: "Notifications", dot: "dot-info" },
    { view: "guest", section: "profile", label: "Profile", dot: "dot-muted" },
    { action: "logout", label: "Logout", dot: "dot-crimson" },
  ],
  travel_agent: [
    { view: "b2c", label: "Explore Hotels", dot: "dot-success" },
    { view: "corridor", label: "Route Planner", dot: "dot-crimson" },
    { view: "guest", section: "saved", label: "Saved Hotels", dot: "dot-warning" },
    { view: "guest", section: "bookings", label: "My Bookings", dot: "dot-success" },
    { view: "guest", section: "notifications", label: "Notifications", dot: "dot-info" },
    { view: "guest", section: "profile", label: "Profile", dot: "dot-muted" },
    { action: "logout", label: "Logout", dot: "dot-crimson" },
  ],
  hotel_owner: [
    { view: "owner", section: "dashboard", label: "Dashboard", dot: "dot-success" },
    { view: "owner", section: "properties", label: "My Properties", dot: "dot-info" },
    { view: "owner", section: "rooms", label: "Room Management", dot: "dot-warning" },
    { view: "owner", section: "allocation", label: "Room Allocation", dot: "dot-info" },
    { view: "owner", section: "bookings", label: "Bookings", dot: "dot-success" },
    { view: "owner", section: "calendar", label: "Availability Calendar", dot: "dot-info" },
    { view: "owner", section: "housekeeping", label: "Housekeeping", dot: "dot-warning" },
    { view: "owner", section: "maintenance", label: "Maintenance", dot: "dot-crimson" },
    { view: "owner", section: "dining", label: "Food & Dining", dot: "dot-success" },
    { view: "owner", section: "pricing", label: "Pricing", dot: "dot-warning" },
    { view: "owner", section: "reviews", label: "Guest Reviews", dot: "dot-info" },
    { view: "owner", section: "reports", label: "Reports", dot: "dot-muted" },
    { view: "owner", section: "settings", label: "Settings", dot: "dot-muted" },
    { action: "logout", label: "Logout", dot: "dot-crimson" },
  ],
  admin: [
    { view: "admin", label: "Administration", dot: "dot-warning" },
    { view: "b2c", label: "Explore Hotels", dot: "dot-success" },
    { view: "corridor", label: "Route Planner", dot: "dot-crimson" },
    { view: "executive", label: "Business Analytics", dot: "dot-info" },
    { action: "logout", label: "Logout", dot: "dot-crimson" },
  ],
  executive: [
    { view: "executive", label: "Business Analytics", dot: "dot-info" },
    { view: "b2c", label: "Explore Hotels", dot: "dot-success" },
    { view: "corridor", label: "Route Planner", dot: "dot-crimson" },
    { view: "guest", section: "profile", label: "Profile", dot: "dot-muted" },
    { action: "logout", label: "Logout", dot: "dot-crimson" },
  ],
};

export function createAuthController({ onAuthChanged, onToast }) {
  let currentUser = null;

  function openModal(tab = "login") {
    const modal = document.getElementById("auth-modal");
    if (!modal) return;
    setTab(tab);
    modal.hidden = false;
    requestAnimationFrame(() => modal.classList.add("modal-open"));
  }

  function closeModal() {
    const modal = document.getElementById("auth-modal");
    if (!modal) return;
    modal.classList.remove("modal-open");
    modal.hidden = true;
  }

  function setTab(tab) {
    document.querySelectorAll(".auth-tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.authTab === tab);
    });
    document.getElementById("auth-login-form").hidden = tab !== "login";
    document.getElementById("auth-register-form").hidden = tab !== "register";
    const fb = document.getElementById("auth-feedback");
    if (fb) fb.hidden = true;
  }

  function showAuthFeedback(msg, ok = false) {
    const fb = document.getElementById("auth-feedback");
    if (!fb) return;
    fb.hidden = false;
    fb.className = `feedback-banner ${ok ? "ok" : "err"}`;
    fb.textContent = msg;
  }

  function updateTopbarUser() {
    const badge = document.getElementById("topbar-session-badge");
    const btn = document.getElementById("btn-auth-trigger");
    if (!badge || !btn) return;
    if (currentUser) {
      const roleLabel = ROLE_DISPLAY[currentUser.primary_role] || currentUser.primary_role;
      badge.textContent = `${currentUser.full_name} · ${roleLabel}`;
      badge.className = "badge badge-success";
      btn.textContent = "Logout";
      btn.dataset.mode = "logout";
    } else {
      badge.textContent = "Guest Browser";
      badge.className = "badge badge-neutral";
      btn.textContent = "Sign In / Register";
      btn.dataset.mode = "login";
    }
  }

  async function logout() {
    await api.authLogout();
    setCsrfToken("");
    currentUser = null;
    updateTopbarUser();
    onToast("Signed out cleanly.", "ok");
    onAuthChanged(null);
  }

  async function checkSession() {
    const res = await api.authMe();
    if (res.ok && res.data?.authenticated && res.data.user) {
      currentUser = res.data.user;
      if (res.data.csrf_token) setCsrfToken(res.data.csrf_token);
    } else {
      currentUser = null;
    }
    updateTopbarUser();
    onAuthChanged(currentUser);
    return currentUser;
  }

  function init() {
    document.getElementById("btn-auth-trigger")?.addEventListener("click", () => {
      if (currentUser) {
        logout();
      } else {
        openModal("login");
      }
    });
    document.getElementById("btn-close-auth")?.addEventListener("click", closeModal);
    document.getElementById("auth-modal")?.addEventListener("click", (e) => {
      if (e.target.id === "auth-modal") closeModal();
    });

    document.querySelectorAll(".auth-tab-btn").forEach((b) => {
      b.addEventListener("click", () => setTab(b.dataset.authTab));
    });

    document.getElementById("auth-login-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const res = await api.authLogin({
        email: String(fd.get("email") || "").trim(),
        password: String(fd.get("password") || ""),
      });
      if (!res.ok) {
        showAuthFeedback(res.data?.detail || "Invalid credentials.", false);
        return;
      }
      currentUser = res.data.user;
      if (res.data.csrf_token) setCsrfToken(res.data.csrf_token);
      updateTopbarUser();
      closeModal();
      onToast(`Signed in as ${currentUser.full_name}`, "ok");
      onAuthChanged(currentUser);
    });

    document.getElementById("auth-register-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const res = await api.authRegister({
        full_name: String(fd.get("full_name") || "").trim(),
        email: String(fd.get("email") || "").trim(),
        phone: String(fd.get("phone") || "").trim(),
        password: String(fd.get("password") || ""),
        role: String(fd.get("role") || "guest"),
      });
      if (!res.ok) {
        showAuthFeedback(res.data?.detail || "Registration failed.", false);
        return;
      }
      showAuthFeedback(res.data.message || "Account registered.", true);
      if (!res.data.requires_approval) {
        onToast("Guest account created! You can now sign in.", "ok");
        setTimeout(() => setTab("login"), 900);
      } else {
        onToast("Application submitted for admin approval.", "ok");
      }
    });
  }

  return { init, checkSession, openModal, closeModal, logout, getUser: () => currentUser };
}
