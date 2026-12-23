/**
 * Smart Checkout & 1-Hop Failover Drawer wired to POST /api/book.
 */

import { api } from "./api-client.js";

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

function genId(prefix) {
  return `${prefix}-${Math.random().toString(16).slice(2, 10)}`;
}

export function createCheckoutController({ onTraceInOps, onToast }) {
  const state = {
    hotel: null,
    idemKey: null,
    corrId: null,
    lastResult: null,
  };

  function setStepper(states) {
    const items = document.querySelectorAll("#checkout-stepper li");
    items.forEach((li) => {
      const key = li.dataset.step;
      li.className = states[key] || "";
    });
  }

  function open(hotel) {
    state.hotel = hotel;
    state.idemKey = genId("idem");
    state.corrId = genId("corr");
    state.lastResult = null;

    document.getElementById("checkout-hotel-title").textContent = hotel.hotel_name;
    document.getElementById("checkout-idem-key").textContent = state.idemKey;
    document.getElementById("checkout-corr-id").textContent = state.corrId;
    document.getElementById("btn-consent-delta").hidden = true;
    document.getElementById("btn-replay-booking").hidden = true;

    const resBox = document.getElementById("checkout-result");
    resBox.hidden = true;
    resBox.innerHTML = "";

    setStepper({ initiated: "step-active" });

    const backups = (hotel.backup_offers || []).map((b) => b.supplier_id).join(", ") || "None";
    document.getElementById("checkout-summary").innerHTML = `
      <h4>${esc(hotel.room_name)} · ${esc(hotel.meal_plan)}</h4>
      <p class="muted">${esc(hotel.city_name)} · Primary: <code>${esc(hotel.winning_supplier)}</code> · Compatible Backups: <code>${esc(backups)}</code></p>
      <div class="kv-list" style="margin:0.5rem 0 0;border-bottom:none;padding-bottom:0;">
        <div><span>Total (Tax-Inclusive)</span><strong>${fmtINR(hotel.total_price)}</strong></div>
        <div><span>Refundability</span><span>${hotel.refundable ? `Free Cancel (${hotel.cancel_deadline_hrs}h)` : "Non-Refundable"}</span></div>
      </div>
    `;

    document.getElementById("checkout-backdrop").hidden = false;
    const dr = document.getElementById("checkout-drawer");
    dr.setAttribute("aria-hidden", "false");
    requestAnimationFrame(() => dr.classList.add("open"));
  }

  function close() {
    const dr = document.getElementById("checkout-drawer");
    dr.classList.remove("open");
    dr.setAttribute("aria-hidden", "true");
    document.getElementById("checkout-backdrop").hidden = true;
  }

  async function submitBooking({ consent = false, replay = false } = {}) {
    if (!state.hotel) return;
    if (consent && !replay) {
      state.idemKey = genId("idem");
      document.getElementById("checkout-idem-key").textContent = state.idemKey;
    }

    setStepper({ initiated: "step-done", validating: "step-active" });

    const mode =
      document.querySelector('input[name="checkout_mode"]:checked')?.value || "normal";
    const primary = state.hotel.best_offer;
    const backups = mode === "safely_stopped" ? [] : state.hotel.backup_offers || [];

    const backupLivePrices = {};
    if (backups.length > 0) {
      backupLivePrices[backups[0].offer_id] =
        mode === "failover_price_jump"
          ? Number((primary.sell_price + 650).toFixed(2))
          : primary.sell_price;
    }

    const payload = {
      idempotency_key: state.idemKey,
      correlation_id: state.corrId,
      offer: primary,
      expected_sell_price: primary.sell_price,
      simulate_live_price: primary.sell_price,
      simulate_supplier_error:
        mode === "failover_ok" || mode === "failover_price_jump" || mode === "safely_stopped",
      simulate_ambiguous_timeout: mode === "ambiguous",
      backup_offers: backups,
      backup_live_prices: backupLivePrices,
      agent_price_consent: consent,
      max_failover_hops: mode === "safely_stopped" ? 0 : 1,
    };

    const res = await api.bookOffer(payload);
    if (!res.ok) {
      onToast(`Booking API error (${res.status})`, "warn");
      return;
    }

    const data = res.data;
    state.lastResult = data;

    // Update live state stepper from real backend response
    if (data.status === "CONFIRMED") {
      setStepper({
        initiated: "step-done",
        validating: data.failover_used ? "step-err" : "step-done",
        failover: data.failover_used ? "step-done" : "step-done",
        outcome: "step-done",
      });
    } else if (data.status === "PRICE_CHANGED_CONFIRM_REQUIRED") {
      setStepper({
        initiated: "step-done",
        validating: data.failover_used ? "step-err" : "step-done",
        failover: "step-done",
        outcome: "step-active",
      });
    } else if (data.status === "AMBIGUOUS_CHECK" || data.status === "DUPLICATE_REPLAY") {
      setStepper({
        initiated: "step-done",
        validating: "step-active",
        failover: "",
        outcome: "step-active",
      });
    } else {
      setStepper({
        initiated: "step-done",
        validating: "step-err",
        failover: "step-err",
        outcome: "step-err",
      });
    }

    document.getElementById("btn-consent-delta").hidden =
      data.status !== "PRICE_CHANGED_CONFIRM_REQUIRED";
    document.getElementById("btn-replay-booking").hidden = false;

    const resBox = document.getElementById("checkout-result");
    resBox.hidden = false;
    resBox.className = "result-panel";
    if (data.status === "CONFIRMED") resBox.classList.add("res-ok");
    else if (
      data.status === "PRICE_CHANGED_CONFIRM_REQUIRED" ||
      data.status === "AMBIGUOUS_CHECK" ||
      data.status === "DUPLICATE_REPLAY"
    )
      resBox.classList.add("res-warn");
    else resBox.classList.add("res-err");

    const deltaLabel =
      data.price_delta !== 0
        ? `${data.price_delta > 0 ? "+" : ""}${fmtINR(data.price_delta)}`
        : "₹0 (Unchanged)";

    resBox.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:0.45rem;">
        <strong>Status: <code>${esc(data.status)}</code></strong>
        <span class="badge ${data.failover_used ? "badge-warning" : "badge-info"}">${
          data.failover_used ? "1-Hop Failover" : "Primary Path"
        }</span>
      </div>
      <p style="margin:0 0 0.55rem;">${esc(data.message)}</p>
      <div class="kv-list">
        <div><span>Fulfilling Supplier</span><code>${esc(data.supplier_id)}</code></div>
        <div><span>Price Delta</span><strong>${deltaLabel}</strong></div>
        <div><span>Booking Reference</span><code>${esc(data.booking_reference || "Not Confirmed")}</code></div>
        <div><span>Correlation ID</span><code>${esc(data.correlation_id)}</code></div>
      </div>
      <div class="row-actions">
        <button type="button" id="btn-print-receipt" class="btn btn-ghost btn-sm">Print Synthetic Receipt</button>
        <button type="button" id="btn-trace-in-ops" class="btn-link">Trace in Admin Timeline &rarr;</button>
      </div>
    `;

    document.getElementById("btn-print-receipt")?.addEventListener("click", () => window.print());
    document.getElementById("btn-trace-in-ops")?.addEventListener("click", () => {
      close();
      onTraceInOps(data.correlation_id);
    });

    onToast(`Checkout status: ${data.status}`, data.confirmed ? "ok" : "warn");
  }

  function init() {
    document.getElementById("btn-close-checkout").addEventListener("click", close);
    document.getElementById("checkout-backdrop").addEventListener("click", close);
    document
      .getElementById("btn-submit-booking")
      .addEventListener("click", () => submitBooking());
    document
      .getElementById("btn-consent-delta")
      .addEventListener("click", () => submitBooking({ consent: true }));
    document
      .getElementById("btn-replay-booking")
      .addEventListener("click", () => submitBooking({ replay: true }));
  }

  return { init, open, close };
}
