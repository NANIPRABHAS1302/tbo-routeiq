/**
 * Main ES Module Entry Point for TBO RouteIQ Hospitality Platform.
 * Wires role-based navigation after authentication across Guest, Travel Agent,
 * Hotel Owner, Administrator, and Executive workspaces.
 */

import { setClientRole } from "./js/api-client.js";
import { createAgentController } from "./js/agent.js";
import { createCorridorController } from "./js/corridor.js";
import { createCheckoutController } from "./js/checkout.js";
import { createAdminController } from "./js/admin.js";
import { createAdminGovController } from "./js/admin-gov.js";
import { createAdminPhase36Controller } from "./js/admin-phase36.js";
import { createExecutiveController } from "./js/executive.js";
import { createOwnerController } from "./js/owner.js";
import { createGuestController } from "./js/guest.js";
import { createNotificationController } from "./js/notifications.js";
import { createTravelAssistantController } from "./js/travel-assistant.js";
import { createSightseeingController } from "./js/sightseeing.js";
import { createAuthController, ROLE_NAV_MENUS } from "./js/auth-ui.js";

const VIEW_LABELS = {
  b2c: "Hotels",
  sightseeing: "Sightseeing & Experiences",
  compare: "Compare Offers",
  corridor: "Route Planner",
  "travel-assistant": "Travel Assistant",
  admin: "Administration",
  executive: "Executive Analytics",
  owner: "Hotel Owner Portal",
  guest: "Account Workspace",
};

function showToast(message, variant = "ok") {
  const container = document.getElementById("toast-container");
  if (!container) return;
  while (container.children.length >= 2) {
    container.firstElementChild.remove();
  }
  const el = document.createElement("div");
  el.className = `toast toast-${variant}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), 2400);
}

document.addEventListener("DOMContentLoaded", async () => {
  const adminCtrl = createAdminController({ onToast: showToast });
  const adminGovCtrl = createAdminGovController({ onToast: showToast });
  const adminP36Ctrl = createAdminPhase36Controller({ onToast: showToast });
  const execCtrl = createExecutiveController({ onToast: showToast });
  const ownerCtrl = createOwnerController({ onToast: showToast });
  const notifCtrl = createNotificationController({ onToast: showToast });
  const travelCtrl = createTravelAssistantController({
    onToast: showToast,
    onNotificationCreated: () => notifCtrl.refreshCount(),
  });

  let corridorCtrl = null;
  let guestCtrl = null;
  let authCtrl = null;
  let sightseeingCtrl = null;

  function navigate(view, section = null, correlationId = null) {
    setClientRole(view === "admin" || view === "executive" ? view : "b2c");
    const crumb = section ? `${VIEW_LABELS[view] || view} · ${section}` : VIEW_LABELS[view] || view;
    document.getElementById("active-role-crumb").textContent = crumb;

    document.querySelectorAll(".sidebar-nav .nav-item").forEach((el) => {
      const matchView = el.dataset.view === view;
      const matchSec = !section || el.dataset.section === section;
      el.classList.toggle("active", matchView && matchSec);
    });

    document.querySelectorAll(".role-view").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `view-${view}`);
    });

    if (view === "admin") {
      adminCtrl.refresh(correlationId);
      adminGovCtrl.refresh();
      const p36Tabs = new Set([
        "property-matching",
        "room-matching",
        "sightseeing-matching",
        "content-enrichment",
        "image-enrichment",
        "ranking-inspector",
      ]);
      if (section && p36Tabs.has(section)) {
        adminP36Ctrl.loadTab(section);
        document.getElementById("admin-p36-inspectors")?.scrollIntoView({ behavior: "smooth", block: "start" });
      } else {
        adminP36Ctrl.loadTab("property-matching");
      }
      if (section === "supplier-health" || section === "supplier-management") {
        document.getElementById("admin-supplier-health-panel")?.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    } else if (view === "executive") {
      execCtrl.refresh();
      if (section && ["inventory-quality", "product-matching", "price-competitiveness", "ranking-performance"].includes(section)) {
        document.getElementById("exec-phase36-panel")?.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    } else if (view === "sightseeing" && sightseeingCtrl) {
      sightseeingCtrl.onShowSightseeing();
    } else if (view === "compare" && sightseeingCtrl) {
      sightseeingCtrl.loadSameProductComparison();
    } else if (view === "corridor" && corridorCtrl) {
      corridorCtrl.onShow();
    } else if (view === "owner") {
      ownerCtrl.renderSection(section || "dashboard");
    } else if (view === "guest" && guestCtrl) {
      guestCtrl.renderGuestSection(section || "home");
    } else if (view === "travel-assistant") {
      travelCtrl.refresh();
    }
  }

  function renderSidebarForUser(user) {
    const nav = document.querySelector(".sidebar-nav");
    if (!nav) return;
    const primary = user ? user.primary_role : "anonymous";
    const items = ROLE_NAV_MENUS[primary] || ROLE_NAV_MENUS.anonymous;
    const sectionTitle =
      primary === "hotel_owner"
        ? "Hotel Owner Portal"
        : primary === "guest"
        ? "Guest Account"
        : primary === "admin"
        ? "Administration"
        : primary === "executive"
        ? "Executive"
        : "Workspace";

    nav.innerHTML =
      `<span class="nav-section-label">${sectionTitle}</span>` +
      items
        .map(
          (item) => `
        <button class="nav-item" type="button"
          ${item.view ? `data-view="${item.view}"` : ""}
          ${item.section ? `data-section="${item.section}"` : ""}
          ${item.action ? `data-action="${item.action}"` : ""}>
          <span class="nav-dot ${item.dot || "dot-muted"}"></span>
          <span class="nav-label">${item.label}</span>
        </button>`
        )
        .join("");

    nav.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (btn.dataset.action === "logout") {
          authCtrl.logout();
          return;
        }
        navigate(btn.dataset.view, btn.dataset.section || null);
      });
    });

    // Show expandable supplier trace ONLY for authorized travel agents / admins
    const traceEl = document.getElementById("agent-routing-details");
    if (traceEl) {
      const roles = new Set(user?.roles || []);
      traceEl.hidden = !(roles.has("travel_agent") || roles.has("admin") || !user);
    }

    // Default landing view per role
    if (primary === "hotel_owner") {
      navigate("owner", "dashboard");
    } else if (primary === "admin") {
      navigate("admin");
    } else if (primary === "executive") {
      navigate("executive");
    } else if (primary === "guest") {
      navigate("guest", "home");
    } else {
      navigate("b2c");
    }
  }

  const checkoutCtrl = createCheckoutController({
    onTraceInOps: (corrId) => navigate("admin", null, corrId),
    onToast: showToast,
  });

  guestCtrl = createGuestController({
    onToast: showToast,
    onNavigate: (view, sec = null) => navigate(view, sec),
    onRequireAuth: () => authCtrl.openModal("login"),
  });

  const agentCtrl = createAgentController({
    onSelectCheckout: (hotel) => checkoutCtrl.open(hotel),
    onViewDetail: (hotelCode) => guestCtrl.openHotelDetail(hotelCode),
    onToast: showToast,
  });

  corridorCtrl = createCorridorController({
    onSelectCheckout: (hotel) => checkoutCtrl.open(hotel),
    onToast: showToast,
  });

  sightseeingCtrl = createSightseeingController({
    onToast: showToast,
    onRequireAuth: () => authCtrl.openModal("login"),
    onNavigate: (view, sec = null) => navigate(view, sec),
  });

  authCtrl = createAuthController({
    onAuthChanged: (user) => {
      if (!user) travelCtrl.stopMonitoring("");
      ownerCtrl.setUser(user);
      guestCtrl.setUser(user);
      notifCtrl.setUser(user);
      sightseeingCtrl.setUser(user);
      renderSidebarForUser(user);
    },
    onToast: showToast,
  });

  // Three primary homepage search tabs (Hotels | Sightseeing & Experiences | Route Planner)
  document.querySelectorAll(".hero-tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => navigate(btn.dataset.homeTab));
  });

  // Collapsible sidebar
  document.getElementById("btn-toggle-sidebar").addEventListener("click", () => {
    document.getElementById("app-shell").classList.toggle("sidebar-collapsed");
    if (corridorCtrl) corridorCtrl.resizeMap();
  });

  // Dark / Light theme toggle
  document.getElementById("btn-theme-toggle").addEventListener("click", () => {
    const html = document.documentElement;
    html.dataset.theme = html.dataset.theme === "dark" ? "light" : "dark";
    execCtrl.rerenderCharts();
    if (corridorCtrl) corridorCtrl.refreshTileTheme();
  });

  // About modal
  document.getElementById("btn-open-about")?.addEventListener("click", () => {
    document.getElementById("about-modal").hidden = false;
  });
  document.getElementById("btn-close-about")?.addEventListener("click", () => {
    document.getElementById("about-modal").hidden = true;
  });
  document.getElementById("about-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "about-modal") e.target.hidden = true;
  });

  checkoutCtrl.init();
  adminCtrl.init();
  adminGovCtrl.init();
  adminP36Ctrl.init();
  execCtrl.init();
  ownerCtrl.init();
  guestCtrl.init();
  notifCtrl.init();
  travelCtrl.init();
  sightseeingCtrl.init();
  corridorCtrl.init();
  authCtrl.init();

  await authCtrl.checkSession();
  await agentCtrl.init();
});
