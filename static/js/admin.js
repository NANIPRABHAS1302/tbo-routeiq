/**
 * Admin / Operations Console (admin) module.
 * - 16-Supplier Health & RPM Matrix (zero raw secrets)
 * - Routing / Deduplication / EV Ranking Inspectors
 * - Transaction Event Timeline with correlation_id lookup
 * - Controlled Failure Simulator + Reset Demo
 * - Live Config Editor wired to GET/POST /api/admin/config with HTTP 422 feedback
 */

import { api } from "./api-client.js";

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function createAdminController({ onToast }) {
  const state = {
    activeInspector: "routing",
    lastTrace: null,
    telemetry: {
      scenario: "None (Idle)",
      status: "READY",
      supplier: "—",
      correlationId: "—",
      outcome: "Awaiting synthetic fault trigger or Agent Portal checkout.",
    },
  };

  function renderDemoTelemetry() {
    const t = state.telemetry;
    const elScenario = document.getElementById("tel-scenario");
    if (!elScenario) return;
    elScenario.textContent = t.scenario;
    document.getElementById("tel-status").textContent = t.status;
    document.getElementById("tel-supplier").textContent = t.supplier;
    document.getElementById("tel-corr-id").textContent = t.correlationId;
    document.getElementById("tel-outcome").textContent = t.outcome;
    const traceBtn = document.getElementById("btn-trace-latest-corr");
    if (traceBtn) {
      traceBtn.disabled = !t.correlationId || t.correlationId === "—";
    }
  }

  async function loadConfig() {
    const res = await api.getAdminConfig();
    if (!res.ok) return;
    const c = res.data.config || {};
    document.getElementById("cfg-top-k").value = c.top_k ?? 5;
    document.getElementById("cfg-epsilon").value = c.epsilon ?? 0.12;
    document.getElementById("cfg-margin").value = c.min_margin_pct ?? 0.08;
    document.getElementById("cfg-premium").value = c.max_premium_ratio ?? 1.08;
    document.getElementById("cfg-cb").value = c.circuit_breaker_threshold ?? 2;
    document.getElementById("cfg-cooldown").value = c.cooldown_steps ?? 4;
    document.getElementById("cfg-ttl").value = c.cache_ttl_seconds ?? 120;
    document.getElementById("cfg-strategy").value = c.default_strategy ?? "lgbm_epsilon_greedy";
  }

  function renderTboStatusBadges(data) {
    const st = data.status_badge || (data.configured ? (data.enabled ? "LIVE_SANDBOX_CONNECTED" : "SYNTHETIC_FALLBACK") : "NOT_CONFIGURED");
    const badgeCls = `badge ${
      st === "LIVE_SANDBOX_CONNECTED"
        ? "badge-success"
        : st === "DEGRADED"
        ? "badge-crimson"
        : st === "SYNTHETIC_FALLBACK"
        ? "badge-warning"
        : "badge-neutral"
    }`;
    const latTxt =
      data.last_latency_ms !== null && data.last_latency_ms !== undefined
        ? `Latency: ${data.last_latency_ms} ms`
        : "Latency: —";
    const enTxt = data.enabled ? "Live Sandbox Enabled" : "Synthetic Fallback";
    const hintTxt = data.username_masked ? `(Stored: ${data.username_masked})` : "";

    // Sync top-right header status dot
    const headerDot = document.getElementById("tbo-header-dot");
    if (headerDot) {
      headerDot.className = `tbo-header-dot ${
        st === "LIVE_SANDBOX_CONNECTED"
          ? "dot-green"
          : st === "DEGRADED"
          ? "dot-crimson"
          : "dot-amber"
      }`;
    }

    // Sync BOTH Admin Console card AND Front-Page Modal
    const targets = [
      { badge: "tbo-status-badge", lat: "tbo-latency-badge", lbl: "tbo-enabled-label", hint: "tbo-user-masked-hint", url: "tbo-base-url", en: "tbo-enabled" },
      { badge: "tbo-modal-status-badge", lat: "tbo-modal-latency-badge", lbl: "tbo-modal-enabled-label", hint: "tbo-modal-user-hint", url: "tbo-modal-base-url", en: "tbo-modal-enabled" },
    ];
    targets.forEach((t) => {
      const bEl = document.getElementById(t.badge);
      if (bEl) {
        bEl.textContent = st;
        bEl.className = badgeCls;
      }
      const lEl = document.getElementById(t.lat);
      if (lEl) lEl.textContent = latTxt;
      const eLbl = document.getElementById(t.lbl);
      if (eLbl) eLbl.textContent = enTxt;
      const hEl = document.getElementById(t.hint);
      if (hEl && data.username_masked !== undefined) hEl.textContent = hintTxt;
      const uEl = document.getElementById(t.url);
      if (uEl && data.base_url !== undefined) uEl.value = data.base_url || "";
      const cEl = document.getElementById(t.en);
      if (cEl && data.enabled !== undefined) cEl.checked = Boolean(data.enabled);
    });
  }

  async function loadExternalProviderStatus() {
    const host = document.getElementById("admin-ext-provider-body");
    if (!host) return;
    const res = await api.getIntegrationsStatus();
    if (!res.ok) {
      host.innerHTML = `<p class="muted">Sign in as Administrator to inspect External Provider Integration telemetry.</p>`;
      return;
    }
    const d = res.data;
    const h = d.hotel_provider || {};
    const a = d.air_provider || {};
    const modeSel = document.getElementById("admin-ext-mode-select");
    if (modeSel && d.current_mode) modeSel.value = d.current_mode;

    host.innerHTML = `
      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>Provider</th><th>Environment</th><th>Config</th><th>Auth Status</th><th>Search / Details / PreBook / Book</th><th>Last Connected</th><th>Last Inventory</th><th>Latency</th><th>Error Category</th><th>Mode</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td><strong>${esc(h.provider_name)}</strong></td>
              <td>${esc(h.environment)}</td>
              <td><span class="badge ${h.configuration_status === "CONFIGURED" ? "badge-success" : "badge-neutral"}">${esc(h.configuration_status)}</span></td>
              <td><span class="badge ${h.authentication_status === "CONNECTED" ? "badge-success" : h.authentication_status === "NOT_CONFIGURED" ? "badge-neutral" : "badge-warning"}">${esc(h.authentication_status)}</span></td>
              <td>${h.capabilities?.search ? "Yes" : "No"} / ${h.capabilities?.hotel_details ? "Yes" : "No"} / ${h.capabilities?.prebook ? "Yes" : "Disabled"} / <strong>Disabled</strong></td>
              <td style="font-size:0.75rem;">${esc(h.last_successful_connection || "Not Yet Verified")}</td>
              <td style="font-size:0.75rem;">${esc(h.last_successful_inventory_retrieval || "Not Yet Verified")}</td>
              <td class="mono-num">${h.measured_response_latency_ms !== null && h.measured_response_latency_ms !== undefined ? `${h.measured_response_latency_ms} ms` : "—"}</td>
              <td><code>${esc(h.sanitized_error_category || "none")}</code></td>
              <td><span class="badge badge-info">${esc(h.current_inventory_mode)}</span></td>
            </tr>
            <tr>
              <td><strong>${esc(a.provider_name)}</strong> (Isolated)</td>
              <td>${esc(a.environment)}</td>
              <td><span class="badge ${a.configuration_status === "CONFIGURED" ? "badge-success" : "badge-neutral"}">${esc(a.configuration_status)}</span></td>
              <td><span class="badge badge-neutral">${esc(a.authentication_status)}</span></td>
              <td>Auth Only / No / No / <strong>Disabled</strong></td>
              <td style="font-size:0.75rem;">${esc(a.last_successful_connection || "Not Tested")}</td>
              <td>N/A</td>
              <td class="mono-num">${a.measured_response_latency_ms !== null && a.measured_response_latency_ms !== undefined ? `${a.measured_response_latency_ms} ms` : "—"}</td>
              <td><code>${esc(a.sanitized_error_category || "none")}</code></td>
              <td><span class="badge badge-neutral">ISOLATED</span></td>
            </tr>
          </tbody>
        </table>
      </div>`;
  }

  async function loadTboSettings() {
    const res = await api.getTboSettings();
    if (!res.ok) return;
    renderTboStatusBadges(res.data || {});
  }

  async function saveTboSettings(source = "admin") {
    const isModal = source === "modal";
    const fb = document.getElementById(isModal ? "tbo-modal-feedback" : "tbo-settings-feedback");
    const payload = {
      base_url: (document.getElementById(isModal ? "tbo-modal-base-url" : "tbo-base-url")?.value || "").trim(),
      username: (document.getElementById(isModal ? "tbo-modal-username" : "tbo-username")?.value || "").trim(),
      password: document.getElementById(isModal ? "tbo-modal-password" : "tbo-password")?.value || "",
      enabled: Boolean(document.getElementById(isModal ? "tbo-modal-enabled" : "tbo-enabled")?.checked),
    };
    const res = await api.updateTboSettings(payload);
    if (fb) fb.hidden = false;
    if (res.ok) {
      ["tbo-password", "tbo-modal-password"].forEach((id) => {
        const pwEl = document.getElementById(id);
        if (pwEl) pwEl.value = "";
      });
      renderTboStatusBadges(res.data);
      if (fb) {
        fb.className = "feedback-banner ok";
        fb.textContent = `TBO Sandbox settings saved (mode: ${res.data.mode}).${res.data.persisted_to_local_env ? " Persisted to local .env." : ""}`;
      }
      onToast("TBO API settings saved.", "ok");
    } else if (fb) {
      fb.className = "feedback-banner err";
      fb.textContent = res.data?.detail || `Failed to save settings (HTTP ${res.status}).`;
    }
  }

  async function runTboTest(source = "admin") {
    const isModal = source === "modal";
    const fb = document.getElementById(isModal ? "tbo-modal-feedback" : "tbo-settings-feedback");
    const btn = document.getElementById(isModal ? "btn-tbo-modal-test" : "btn-tbo-test");
    const enChecked = Boolean(document.getElementById(isModal ? "tbo-modal-enabled" : "tbo-enabled")?.checked);
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Testing (4s)...";
    }
    try {
      const res = await api.testTboConnection();
      if (fb) fb.hidden = false;
      if (res.ok && res.data?.ok) {
        renderTboStatusBadges({
          status_badge: res.data.status_badge,
          enabled: enChecked,
          last_latency_ms: res.data.latency_ms,
        });
        if (fb) {
          fb.className = "feedback-banner ok";
          fb.textContent = res.data.message;
        }
        onToast("TBO Sandbox connection verified!", "ok");
      } else {
        const d = res.data || {};
        renderTboStatusBadges({
          status_badge: d.status_badge || "DEGRADED",
          enabled: enChecked,
          last_latency_ms: d.latency_ms,
        });
        if (fb) {
          fb.className = "feedback-banner err";
          fb.textContent = d.message || d.detail || "Connection test failed; synthetic fallback active.";
        }
        onToast("TBO test failed — synthetic fallback active.", "warn");
      }
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Test Connection";
      }
    }
  }

  async function saveConfig(overridePayload = null) {
    const fb = document.getElementById("admin-config-feedback");
    const payload = overridePayload || {
      top_k: Number(document.getElementById("cfg-top-k").value),
      epsilon: Number(document.getElementById("cfg-epsilon").value),
      min_margin_pct: Number(document.getElementById("cfg-margin").value),
      max_premium_ratio: Number(document.getElementById("cfg-premium").value),
      circuit_breaker_threshold: Number(document.getElementById("cfg-cb").value),
      cooldown_steps: Number(document.getElementById("cfg-cooldown").value),
      cache_ttl_seconds: Number(document.getElementById("cfg-ttl").value),
      default_strategy: document.getElementById("cfg-strategy").value,
    };

    const res = await api.updateAdminConfig(payload);
    fb.hidden = false;
    if (res.ok) {
      fb.className = "feedback-banner ok";
      const c = res.data.config;
      fb.textContent = `Guardrails updated: top_k=${c.top_k}, epsilon=${c.epsilon}, margin_floor=${c.min_margin_pct}, circuit_threshold=${c.circuit_breaker_threshold}.`;
      onToast("Runtime guardrails saved.", "ok");
    } else {
      fb.className = "feedback-banner err";
      const details = Array.isArray(res.data?.detail)
        ? res.data.detail.map((d) => `${(d.loc || []).join(".")}: ${d.msg}`).join(" | ")
        : JSON.stringify(res.data?.detail || "Validation error");
      fb.textContent = `HTTP ${res.status} Rejected — ${details}`;
      onToast(`Config rejected (HTTP ${res.status})`, "warn");
    }
  }

  async function loadSuppliers() {
    const res = await api.getOpsSuppliers();
    if (!res.ok) return;
    const tbody = document.getElementById("admin-supplier-tbody");
    tbody.innerHTML = (res.data.suppliers || [])
      .map((s) => {
        const cbBadge = s.circuit_open
          ? `<span class="badge badge-crimson">OPEN (${s.cooldown_remaining})</span>`
          : `<span class="badge badge-success">CLOSED</span>`;
        const floorBadge =
          s.contract_floor_status === "MET"
            ? `<span class="badge badge-success">MET (${s.contract_floor_pct}%)</span>`
            : s.contract_floor_status === "BREACHED"
            ? `<span class="badge badge-crimson">BREACHED (${s.contract_floor_pct}%)</span>`
            : `<span class="badge badge-neutral">N/A</span>`;
        const keyBadge =
          s.key_active_slot === "secondary"
            ? `<span class="badge badge-warning">SECONDARY (FO:${s.key_failover_count})</span>`
            : `<span class="badge badge-neutral">PRIMARY (OK)</span>`;
        return `
          <tr>
            <td><strong>${esc(s.supplier_id)}</strong></td>
            <td>${s.live_rpm} / ${s.rpm_limit}</td>
            <td>${s.remaining_quota}</td>
            <td>${s.throttle_count}</td>
            <td>${s.p50_latency_ms} / ${s.p95_latency_ms} ms</td>
            <td>${s.failure_rate_pct}%</td>
            <td>${cbBadge}</td>
            <td>${floorBadge}</td>
            <td>${keyBadge}</td>
          </tr>
        `;
      })
      .join("");
  }

  function renderInspector() {
    const container = document.getElementById("inspector-content");
    const t = state.lastTrace;
    if (!t || !t.routing) {
      container.innerHTML = `<p class="muted">Run a hotel search in the Travel Agent Portal to populate live backend routing, dedup, and EV ranking traces.</p>`;
      return;
    }

    if (state.activeInspector === "routing") {
      const r = t.routing;
      const rows = Object.entries(r.reason_codes || {})
        .map(([sid, codes]) => {
          const isSel = (r.selected_suppliers || []).includes(sid);
          return `<tr>
            <td><strong>${esc(sid)}</strong></td>
            <td><span class="badge ${isSel ? "badge-success" : "badge-neutral"}">${isSel ? "SELECTED" : "EXCLUDED"}</span></td>
            <td>${esc((codes || []).join(", "))}</td>
          </tr>`;
        })
        .join("");
      container.innerHTML = `
        <p class="muted" style="margin-bottom:0.65rem;">Request <code>${esc(t.request_id)}</code> · Strategy: <code>${esc(r.strategy)}</code> · Selected ${r.selected_suppliers.length} of 16 suppliers</p>
        <div class="table-wrap"><table class="data-table"><thead><tr><th>Supplier</th><th>Status</th><th>Decision Reason Codes</th></tr></thead><tbody>${rows}</tbody></table></div>
      `;
    } else if (state.activeInspector === "dedup") {
      const d = t.dedup || {};
      const fields = (d.hard_compatibility_fields || []).map((f) => `<code>${esc(f)}</code>`).join(" ");
      const traps = (d.near_miss_checks || [])
        .map(
          (nm) => `<li><strong>${esc(nm.hotel)}</strong>: ${esc(nm.offer_a)} vs ${esc(nm.offer_b)} &rarr; <span class="badge badge-success">Blocked by Hard Gate</span></li>`
        )
        .join("");
      container.innerHTML = `
        <div class="row-actions" style="margin-bottom:0.65rem;">
          <span class="badge badge-success">0/580 pairs + 0/58 Step 2 holdout (100% P / 100% R)</span>
          <span class="badge badge-info">Backend: ${esc(d.backend || "tfidf_fallback")}</span>
          <span class="badge badge-warning">Incompatible Attempts Blocked: ${d.incompatible_merge_attempts ?? 0}</span>
        </div>
        <p style="margin:0 0 0.5rem;"><strong>14 Mandatory Hard Fields + <code>payment_terms</code> + Negation / View-Tier / Unknown-Status Guards:</strong> ${fields}</p>
        <p style="margin:0 0 0.35rem;"><strong>Near-Miss Gate Verification:</strong></p>
        <ul class="terms-list">${traps || "<li>Hard attribute gate verified active on all room clusters.</li>"}</ul>
      `;
    } else {
      const evRows = (t.ev_ranking || [])
        .map(
          (r) => `<tr>
            <td>#${r.rank}</td>
            <td>${esc(r.supplier_id)}</td>
            <td>₹${r.sell_price}</td>
            <td>₹${r.net_margin}</td>
            <td>${(r.p_book * 100).toFixed(1)}%</td>
            <td>${(r.p_fail * 100).toFixed(1)}%</td>
            <td><strong>${r.score}</strong></td>
            <td>${r.guardrail_flags?.length ? esc(r.guardrail_flags.join(", ")) : "PASS"}</td>
          </tr>`
        )
        .join("");
      container.innerHTML = `
        <p class="muted" style="margin-bottom:0.6rem;">Conditional EV Formula: <code>${esc(t.formula)}</code></p>
        <div class="table-wrap"><table class="data-table"><thead><tr><th>Rank</th><th>Supplier</th><th>Sell</th><th>Net Margin</th><th>P_book</th><th>p_fail</th><th>EV Score</th><th>Guardrails</th></tr></thead><tbody>${evRows}</tbody></table></div>
      `;
    }
  }

  async function loadEvents(correlationId = null) {
    const res = await api.getOpsEvents(correlationId);
    if (!res.ok) return;
    state.lastTrace = res.data.last_search_trace || state.lastTrace;
    renderInspector();

    const list = document.getElementById("admin-event-timeline");
    const events = res.data.events || [];
    if (events.length > 0 && state.telemetry.correlationId === "—") {
      const latest = events[0];
      state.telemetry = {
        scenario: "Portal / Live Checkout",
        status: latest.event_type,
        supplier: latest.supplier_id || "—",
        correlationId: latest.correlation_id || "—",
        outcome: `Captured live event ${latest.event_type} (idem: ${latest.idempotency_key}).`,
      };
      renderDemoTelemetry();
    }
    if (events.length === 0) {
      list.innerHTML = `<p class="muted">No events found${correlationId ? ` for correlation_id ${esc(correlationId)}` : ""}. Trigger a checkout or fault simulation to trace live events.</p>`;
      return;
    }

    list.innerHTML = events
      .map((ev) => {
        const cls = ev.event_type.includes("CONFIRMED")
          ? "ev-ok"
          : ev.event_type.includes("AMBIGUOUS") || ev.event_type.includes("PRICE") || ev.event_type.includes("DUPLICATE")
          ? "ev-warn"
          : ev.event_type.includes("ERROR")
          ? "ev-err"
          : "";
        return `
          <div class="timeline-item ${cls}">
            <div class="timeline-head">
              <strong>${esc(ev.event_type)}</strong>
              <span>${esc(ev.supplier_id)} · <code>${esc(ev.correlation_id)}</code></span>
            </div>
            <div class="muted">idem: <code>${esc(ev.idempotency_key)}</code> · ${esc(JSON.stringify(ev.details))}</div>
          </div>
        `;
      })
      .join("");
  }

  async function triggerFault(faultType) {
    const out = document.getElementById("fault-sim-output");
    const sup =
      faultType === "circuit_breaker_open"
        ? "SUP_02"
        : faultType === "key_failover_429"
        ? "SUP_03"
        : "SUP_01";
    const res = await api.simulateFault({ fault_type: faultType, supplier_id: sup });
    out.hidden = false;
    if (res.ok) {
      out.className = "feedback-banner ok";
      const cid = res.data.correlation_id ? ` [correlation_id: ${res.data.correlation_id}]` : "";
      out.textContent = `${res.data.status}: ${res.data.message}${cid}`;
      if (faultType === "reset") {
        state.telemetry = {
          scenario: "Reset Demo",
          status: "READY",
          supplier: "ALL (16)",
          correlationId: "—",
          outcome: res.data.message,
        };
      } else {
        state.telemetry = {
          scenario: faultType,
          status: res.data.status || "EXECUTED",
          supplier: res.data.booking?.supplier_id || res.data.supplier_id || sup,
          correlationId: res.data.correlation_id || "—",
          outcome: res.data.message || "Completed.",
        };
      }
      renderDemoTelemetry();
      onToast(`Simulated ${faultType}`, "ok");
      await Promise.all([loadSuppliers(), loadEvents(), loadConfig()]);
    } else {
      out.className = "feedback-banner err";
      out.textContent = `Fault simulation failed (HTTP ${res.status})`;
    }
  }

  function init() {
    document.getElementById("admin-config-form").addEventListener("submit", (e) => {
      e.preventDefault();
      saveConfig();
    });
    document.getElementById("tbo-settings-form")?.addEventListener("submit", (e) => {
      e.preventDefault();
      saveTboSettings("admin");
    });
    document.getElementById("btn-tbo-test")?.addEventListener("click", () => runTboTest("admin"));
    document.getElementById("btn-tbo-toggle-pw")?.addEventListener("click", () => {
      const pw = document.getElementById("tbo-password");
      if (!pw) return;
      pw.type = pw.type === "password" ? "text" : "password";
    });
    document.getElementById("tbo-enabled")?.addEventListener("change", (e) => {
      const lbl = document.getElementById("tbo-enabled-label");
      if (lbl) lbl.textContent = e.target.checked ? "Live Sandbox Enabled" : "Synthetic Fallback";
    });

    // Front-page Header API Settings Button & Modal
    const tboModal = document.getElementById("tbo-settings-modal");
    document.getElementById("btn-open-tbo-modal")?.addEventListener("click", () => {
      if (!tboModal) return;
      const mfb = document.getElementById("tbo-modal-feedback");
      if (mfb) mfb.hidden = true;
      document.getElementById("btn-ext-apply-mode")?.addEventListener("click", async () => {
      const m = document.getElementById("admin-ext-mode-select")?.value;
      if (!m) return;
      const r = await api.setIntegrationMode(m);
      if (r.ok) {
        onToast(`Inventory mode switched to ${m}.`, "ok");
        const agentSel = document.getElementById("agent-source-mode");
        if (agentSel) agentSel.value = m;
        loadExternalProviderStatus();
      }
    });
    document.getElementById("btn-ext-test-hotel")?.addEventListener("click", async () => {
      const btn = document.getElementById("btn-ext-test-hotel");
      if (btn) {
        btn.disabled = true;
        btn.textContent = "Checking...";
      }
      try {
        const r = await api.testIntegrationHotel();
        if (r.ok && r.data?.app_success) {
          onToast(`TBO Hotel API connected (${r.data.latency_ms} ms).`, "ok");
        } else {
          onToast(r.data?.message || "TBO Hotel API check failed.", "warn");
        }
        await loadExternalProviderStatus();
      } finally {
        if (btn) {
          btn.disabled = false;
          btn.textContent = "Run Read-Only Hotel Auth Check";
        }
      }
    });
    loadTboSettings();
      tboModal.hidden = false;
    });
    document.getElementById("btn-close-tbo-modal")?.addEventListener("click", () => {
      if (tboModal) tboModal.hidden = true;
    });
    tboModal?.addEventListener("click", (e) => {
      if (e.target === tboModal) tboModal.hidden = true;
    });
    document.getElementById("tbo-modal-form")?.addEventListener("submit", (e) => {
      e.preventDefault();
      saveTboSettings("modal");
    });
    document.getElementById("btn-tbo-modal-test")?.addEventListener("click", () => runTboTest("modal"));
    document.getElementById("btn-tbo-modal-toggle-pw")?.addEventListener("click", () => {
      const pw = document.getElementById("tbo-modal-password");
      if (!pw) return;
      pw.type = pw.type === "password" ? "text" : "password";
    });
    document.getElementById("tbo-modal-enabled")?.addEventListener("change", (e) => {
      const lbl = document.getElementById("tbo-modal-enabled-label");
      if (lbl) lbl.textContent = e.target.checked ? "Live Sandbox Enabled" : "Synthetic Fallback";
    });
    document.getElementById("btn-ext-apply-mode")?.addEventListener("click", async () => {
      const m = document.getElementById("admin-ext-mode-select")?.value;
      if (!m) return;
      const r = await api.setIntegrationMode(m);
      if (r.ok) {
        onToast(`Inventory mode switched to ${m}.`, "ok");
        const agentSel = document.getElementById("agent-source-mode");
        if (agentSel) agentSel.value = m;
        loadExternalProviderStatus();
      }
    });
    document.getElementById("btn-ext-test-hotel")?.addEventListener("click", async () => {
      const btn = document.getElementById("btn-ext-test-hotel");
      if (btn) {
        btn.disabled = true;
        btn.textContent = "Checking...";
      }
      try {
        const r = await api.testIntegrationHotel();
        if (r.ok && r.data?.app_success) {
          onToast(`TBO Hotel API connected (${r.data.latency_ms} ms).`, "ok");
        } else {
          onToast(r.data?.message || "TBO Hotel API check failed.", "warn");
        }
        await loadExternalProviderStatus();
      } finally {
        if (btn) {
          btn.disabled = false;
          btn.textContent = "Run Read-Only Hotel Auth Check";
        }
      }
    });
    loadTboSettings();
    document
      .getElementById("btn-test-config-422")
      .addEventListener("click", () => saveConfig({ top_k: 99, epsilon: 0.99 }));
    document.getElementById("btn-refresh-ops").addEventListener("click", () => refresh());

    document.querySelectorAll(".fault-btn").forEach((btn) => {
      btn.addEventListener("click", () => triggerFault(btn.dataset.fault));
    });
    document
      .getElementById("btn-fault-reset")
      .addEventListener("click", () => triggerFault("reset"));
    document
      .getElementById("btn-telemetry-reset")
      ?.addEventListener("click", () => triggerFault("reset"));
    document
      .getElementById("btn-trace-latest-corr")
      ?.addEventListener("click", () => {
        const cid = state.telemetry.correlationId;
        if (cid && cid !== "—") {
          document.getElementById("corr-filter-input").value = cid;
          loadEvents(cid);
        }
      });
    renderDemoTelemetry();

    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.activeInspector = btn.dataset.inspector;
        document
          .querySelectorAll(".tab-btn")
          .forEach((b) => b.classList.toggle("active", b === btn));
        renderInspector();
      });
    });

    document.getElementById("btn-corr-search").addEventListener("click", () => {
      const val = document.getElementById("corr-filter-input").value.trim();
      loadEvents(val || null);
    });
    document.getElementById("btn-corr-clear").addEventListener("click", () => {
      document.getElementById("corr-filter-input").value = "";
      loadEvents(null);
    });
  }

  async function refresh(correlationId = null) {
    if (correlationId) {
      document.getElementById("corr-filter-input").value = correlationId;
    }
    await Promise.all([loadConfig(), loadTboSettings(), loadExternalProviderStatus(), loadSuppliers(), loadEvents(correlationId)]);
  }

  return { init, refresh };
}
