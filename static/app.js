/**
 * Main ES Module Entry Point for TBO RouteIQ Three-Role B2B Web Platform.
 */

import { setClientRole } from "./js/api-client.js";
import { createAgentController } from "./js/agent.js";
import { createCorridorController } from "./js/corridor.js";
import { createCheckoutController } from "./js/checkout.js";
import { createAdminController } from "./js/admin.js";
import { createExecutiveController } from "./js/executive.js";

const ROLE_LABELS = {
  b2c: "Travel Agent Portal (b2c)",
  corridor: "Transit Route Search (Corridor Stopovers)",
  admin: "Admin / Operations Console (admin)",
  executive: "Executive Hub (executive)",
};

function showToast(message, variant = "ok") {
  const container = document.getElementById("toast-container");
  if (!container) return;
  const el = document.createElement("div");
  el.className = `toast toast-${variant}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

document.addEventListener("DOMContentLoaded", async () => {
  const adminCtrl = createAdminController({ onToast: showToast });
  const execCtrl = createExecutiveController({ onToast: showToast });
  let corridorCtrl = null;

  function switchRole(role, correlationId = null) {
    setClientRole(role === "corridor" ? "b2c" : role);
    document.getElementById("active-role-crumb").textContent = ROLE_LABELS[role] || role;

    document.querySelectorAll(".role-pill, .nav-item[data-role]").forEach((el) => {
      const active = el.dataset.role === role;
      el.classList.toggle("active", active);
      if (el.getAttribute("role") === "tab") {
        el.setAttribute("aria-selected", String(active));
      }
    });

    document.querySelectorAll(".role-view").forEach((view) => {
      view.classList.toggle("active", view.id === `view-${role}`);
    });

    if (role === "admin") {
      adminCtrl.refresh(correlationId);
    } else if (role === "executive") {
      execCtrl.refresh();
    } else if (role === "corridor" && corridorCtrl) {
      corridorCtrl.onShow();
    }
  }

  const checkoutCtrl = createCheckoutController({
    onTraceInOps: (corrId) => switchRole("admin", corrId),
    onToast: showToast,
  });

  const agentCtrl = createAgentController({
    onSelectCheckout: (hotel) => checkoutCtrl.open(hotel),
    onToast: showToast,
  });

  corridorCtrl = createCorridorController({
    onSelectCheckout: (hotel) => checkoutCtrl.open(hotel),
    onToast: showToast,
  });

  // Bind role switchers (top nav pills + sidebar items)
  document.querySelectorAll(".role-pill, .nav-item[data-role]").forEach((el) => {
    el.addEventListener("click", () => switchRole(el.dataset.role));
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

  checkoutCtrl.init();
  adminCtrl.init();
  execCtrl.init();
  corridorCtrl.init();
  await agentCtrl.init();
});
