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
    { view: "b2c", label: "Hotels", dot: "dot-success" },
    { view: "sightseeing", label: "Sightseeing & Experiences", dot: "dot-amber" },
    { view: "compare", label: "Compare Offers", dot: "dot-info" },
    { view: "corridor", label: "Route Planner", dot: "dot-crimson" },
  ],
  guest: [
    { view: "guest", section: "home", label: "Home", dot: "dot-info" },
    { view: "b2c", label: "Hotels", dot: "dot-success" },
    { view: "sightseeing", label: "Sightseeing & Experiences", dot: "dot-warning" },
    { view: "compare", label: "Compare Offers", dot: "dot-info" },
    { view: "corridor", label: "Route Planner", dot: "dot-crimson" },
    { view: "guest", section: "saved", label: "Saved Items", dot: "dot-warning" },
    { view: "guest", section: "bookings", label: "My Bookings", dot: "dot-success" },
    { view: "guest", section: "notifications", label: "Notifications", dot: "dot-info" },
    { view: "guest", section: "profile", label: "Profile", dot: "dot-muted" },
    { action: "logout", label: "Logout", dot: "dot-crimson" },
  ],
  travel_agent: [
    { view: "guest", section: "home", label: "Home", dot: "dot-info" },
    { view: "b2c", label: "Hotels", dot: "dot-success" },
    { view: "sightseeing", label: "Sightseeing & Experiences", dot: "dot-warning" },
    { view: "compare", label: "Compare Offers", dot: "dot-info" },
    { view: "corridor", label: "Route Planner", dot: "dot-crimson" },
    { view: "guest", section: "saved", label: "Saved Items", dot: "dot-warning" },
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
    { view: "admin", section: "inventory-overview", label: "Inventory Overview", dot: "dot-info" },
    { view: "admin", section: "supplier-management", label: "Supplier Management", dot: "dot-warning" },
    { view: "admin", section: "property-matching", label: "Property Matching", dot: "dot-crimson" },
    { view: "admin", section: "room-matching", label: "Room Matching", dot: "dot-success" },
    { view: "admin", section: "sightseeing-matching", label: "Sightseeing Matching", dot: "dot-warning" },
    { view: "admin", section: "content-enrichment", label: "Content Enrichment", dot: "dot-info" },
    { view: "admin", section: "ranking-inspector", label: "Ranking Inspector", dot: "dot-success" },
    { view: "admin", section: "booking-recovery", label: "Booking Recovery", dot: "dot-crimson" },
    { view: "admin", section: "supplier-health", label: "Supplier Health", dot: "dot-warning" },
    { view: "admin", section: "platform-governance", label: "Platform Governance", dot: "dot-info" },
    { view: "admin", section: "audit-logs", label: "Audit Logs", dot: "dot-muted" },
    { view: "admin", section: "developer-tools", label: "Developer Tools", dot: "dot-muted" },
    { action: "logout", label: "Logout", dot: "dot-crimson" },
  ],
  executive: [
    { view: "executive", section: "business-overview", label: "Business Overview", dot: "dot-info" },
    { view: "executive", section: "inventory-quality", label: "Inventory Quality", dot: "dot-success" },
    { view: "executive", section: "supplier-efficiency", label: "Supplier Efficiency", dot: "dot-crimson" },
    { view: "executive", section: "product-matching", label: "Product Matching", dot: "dot-warning" },
    { view: "executive", section: "price-competitiveness", label: "Price Competitiveness", dot: "dot-info" },
    { view: "executive", section: "ranking-performance", label: "Ranking Performance", dot: "dot-success" },
    { view: "executive", section: "booking-conversion", label: "Booking Conversion", dot: "dot-warning" },
    { view: "executive", section: "benchmark-results", label: "Benchmark Results", dot: "dot-crimson" },
    { action: "logout", label: "Logout", dot: "dot-crimson" },
  ],
};

export function createAuthController({ onAuthChanged, onToast }) {
  let currentUser = null;

  async function loadProviders() {
    const res = await api.authProviders();
    if (!res.ok) return;
    const p = res.data || {};
    const gBtn = document.getElementById("btn-auth-google");
    const otpTab = document.getElementById("tab-auth-otp");
    const pkBtn = document.getElementById("btn-auth-passkey");
    const statusNote = document.getElementById("auth-providers-note");

    if (gBtn) {
      gBtn.hidden = !p.google_oidc?.configured;
    }
    if (otpTab) {
      otpTab.hidden = !p.phone_otp?.configured;
    }
    if (pkBtn) {
      const webauthnClient = typeof window.PublicKeyCredential !== "undefined";
      pkBtn.hidden = !(p.passkeys_webauthn?.configured && webauthnClient);
    }
    if (statusNote) {
      const pending = [];
      if (!p.google_oidc?.configured) pending.push("Google Sign-In");
      if (!p.phone_otp?.configured) pending.push("Phone OTP");
      if (!p.password_recovery?.configured) pending.push("Email Recovery");
      statusNote.textContent = pending.length
        ? `External providers pending server configuration: ${pending.join(", ")}. Email & Password (Argon2id) and Passkeys are ready.`
        : "All authentication providers configured.";
    }
  }

  function openModal(tab = "login", presetRole = null) {
    const modal = document.getElementById("auth-modal");
    if (!modal) return;
    setTab(tab);
    if (presetRole) {
      const sel = document.querySelector("#auth-register-form select[name='role']");
      if (sel) sel.value = presetRole;
    }
    loadProviders();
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
    const otpForm = document.getElementById("auth-otp-form");
    if (otpForm) otpForm.hidden = tab !== "otp";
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
        remember_me: fd.get("remember_me") === "on",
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

    document.getElementById("btn-auth-continue-guest")?.addEventListener("click", () => {
      closeModal();
      onToast("Continuing as Guest Browser.", "ok");
    });

    document.getElementById("btn-auth-register-property")?.addEventListener("click", () => {
      openModal("register", "hotel_owner");
    });

    document.getElementById("btn-auth-google")?.addEventListener("click", async () => {
      const r = await api.googleOidcStart();
      if (r.ok && r.data?.authorization_url) {
        window.location.href = r.data.authorization_url;
      } else {
        showAuthFeedback(r.data?.detail || "Google Sign-In is not configured on this server.", false);
      }
    });

    document.getElementById("btn-otp-send")?.addEventListener("click", async () => {
      const form = document.getElementById("auth-otp-form");
      const fd = new FormData(form);
      const r = await api.requestPhoneOtp({
        country_code: String(fd.get("country_code") || "+91"),
        phone_number: String(fd.get("phone_number") || ""),
      });
      showAuthFeedback(r.ok ? r.data.message : r.data?.detail || "OTP request failed.", r.ok);
    });

    document.getElementById("auth-otp-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const r = await api.verifyPhoneOtp({
        country_code: String(fd.get("country_code") || "+91"),
        phone_number: String(fd.get("phone_number") || ""),
        otp_code: String(fd.get("otp_code") || ""),
      });
      if (!r.ok) {
        showAuthFeedback(r.data?.detail || "OTP verification failed.", false);
        return;
      }
      currentUser = r.data.user;
      if (r.data.csrf_token) setCsrfToken(r.data.csrf_token);
      updateTopbarUser();
      closeModal();
      onToast(`Signed in via Phone OTP`, "ok");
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
