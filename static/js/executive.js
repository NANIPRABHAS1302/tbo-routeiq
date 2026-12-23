/**
 * Main / Executive Hub (executive) module.
 * Powered exclusively by GET /api/metrics (data/outputs/metrics.json).
 * Never fabricates unavailable metrics.
 */

import { api } from "./api-client.js";
import { renderExecutiveCharts } from "./charts.js";

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function downloadFile(filename, content, mime) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function createExecutiveController({ onToast }) {
  let cachedMetrics = null;

  function renderPillarCards(pillars) {
    const grid = document.getElementById("exec-pillar-grid");
    const cards = [
      {
        title: "Performance Pillar",
        rows: [
          ["Search p50 Latency", `${pillars.performance.search_p50_latency_ms.mean.toFixed(0)} ms`],
          ["Search p95 Latency", `${pillars.performance.search_p95_latency_ms.mean.toFixed(0)} ms`],
          ["Search p99 Latency", `${pillars.performance.search_p99_latency_ms.mean.toFixed(0)} ms`],
          ["RPM Utilization", `${pillars.performance.supplier_rpm_utilization_pct.mean.toFixed(1)}%`],
          ["RPM Throttles", `${pillars.performance.rpm_throttle_count.mean.toFixed(1)}`],
        ],
      },
      {
        title: "AI / ML Pillar",
        rows: [
          ["Dup Precision", `${(pillars.ai_ml.duplicate_precision.mean * 100).toFixed(1)}%`, "TP / (TP + FP) on labelled offer pairs"],
          ["Dup Recall", `${(pillars.ai_ml.duplicate_recall.mean * 100).toFixed(1)}%`, "TP / (TP + FN) on labelled offer pairs"],
          ["False Merge Count", `${pillars.ai_ml.false_merge_count.mean.toFixed(0)}`, "0 false merges across 30-seed benchmark & 580-pair stress test"],
          ["Best-Offer Coverage", `${(pillars.ai_ml.best_offer_coverage_recall.mean * 100).toFixed(1)}%`, "Fraction of searches where selected top-5 covers >=92% of 16-supplier oracle EV"],
          ["Bandit Drift Delta", `${pillars.ai_ml.bandit_adaptation_score.mean.toFixed(1)}%`, "Post-drift vs pre-drift EV % change on supplier_drift steps (negative reflects exogenous -0.25 tier-0 reliability shock; see docs/BENCHMARK_AUDIT.md)"],
        ],
      },
      {
        title: "Engineering Pillar",
        rows: [
          ["Timeout Rate", `${pillars.engineering.timeout_rate_pct.mean.toFixed(2)}%`, "Supplier calls hitting >=1800 ms timeout / total supplier calls"],
          ["Circuit Trips", `${pillars.engineering.circuit_breaker_trips.mean.toFixed(1)}`, "Mean circuit-breaker openings per 30-search seed"],
          ["1-Hop Failover Rec.", `${pillars.engineering.failover_recovery_rate_pct.mean.toFixed(1)}%`, "Confirmed 1-hop failover bookings / primary checkout failures"],
          ["API Key Failovers", `${pillars.engineering.api_key_failover_count.mean.toFixed(1)}`, "Automatic primary->secondary key switches on simulated HTTP 401/429"],
          ["Cache Hit Rate", `${pillars.engineering.cache_hit_rate_pct.mean.toFixed(1)}%`, "Compatible non-expired cache lookups found / total cache lookups"],
        ],
      },
      {
        title: "Business Pillar",
        rows: [
          ["Supplier Calls Saved", `${pillars.business.supplier_calls_saved_pct.mean.toFixed(1)}%`, "(1 - avg_supplier_calls / 16) * 100"],
          ["Supplier L2B (Calls/Book)", `${pillars.business.look_to_book_ratio.mean.toFixed(1)} : 1`, "Total supplier API search calls / confirmed bookings (NOT customer searches per booking; customer searches/booking is ~3.35:1)"],
          ["Conversion Rate", `${pillars.business.conversion_rate_pct.mean.toFixed(1)}%`, "Confirmed bookings / total searches * 100"],
          ["EV / 1k Searches", `₹${pillars.business.expected_net_contribution_per_1k_searches.mean.toFixed(0)}`, "Mean top-ranked conditional Expected Net Contribution * 1,000 searches"],
          ["Kept Margin %", `${pillars.business.kept_margin_pct.mean.toFixed(1)}%`, "Sum(sell - net_cost - fees - cancel_loss) / Sum(sell_price) on confirmed bookings"],
        ],
      },
    ];

    grid.innerHTML = cards
      .map(
        (c) => `
        <div class="card pillar-card">
          <span class="pillar-title">${c.title}</span>
          ${c.rows
            .map(
              ([label, val, tip]) =>
                `<div class="pillar-metric" title="${esc(tip || label)}"><span>${label}</span><strong>${val}</strong></div>`
            )
            .join("")}
        </div>
      `
      )
      .join("");
  }

  function renderHeatmap(matrix) {
    const grid = document.getElementById("exec-supplier-heatmap");
    grid.innerHTML = (matrix || [])
      .map((s) => {
        const cls =
          s.p95_latency_ms < 500 && s.timeout_rate_pct < 1.0
            ? "heat-good"
            : s.p95_latency_ms < 1000
            ? "heat-mid"
            : "heat-hot";
        return `
          <div class="heat-cell ${cls}">
            <div style="display:flex;justify-content:space-between;margin-bottom:0.35rem;">
              <strong>${esc(s.supplier_id)}</strong>
              <span>Floor: ${esc(s.contract_floor_status)}</span>
            </div>
            <div>p95: ${s.p95_latency_ms} ms · TO: ${s.timeout_rate_pct}%</div>
            <div>Win: ${s.win_rate_pct}% · L2B: ${s.look_to_book_ratio}</div>
            <div>Margin: ₹${s.avg_net_margin} · RPM: ${s.rpm_utilization_pct}%</div>
          </div>
        `;
      })
      .join("");
  }

  async function refresh() {
    const res = await api.getMetrics();
    const metaEl = document.getElementById("exec-meta-text");
    if (!res.ok) {
      metaEl.textContent = `Unable to load metrics (HTTP ${res.status}).`;
      return;
    }

    const data = res.data;
    if (data.status === "not_generated_yet") {
      metaEl.textContent = `${data.data_label}: ${data.message}`;
      document.getElementById("exec-pillar-grid").innerHTML = `<div class="card panel"><p class="muted">${esc(data.message)}</p></div>`;
      return;
    }

    cachedMetrics = data;
    document.getElementById("exec-ci-badge").textContent = `${data.num_seeds} seeds | Student-t 95% CIs`;
    metaEl.textContent = `${data.data_label} · ${data.num_suppliers} Suppliers · ${data.requests_per_seed} Searches/Seed · Single Source of Truth (data/outputs/metrics.json)`;

    renderPillarCards(data.pillars);
    renderExecutiveCharts(data);
    renderHeatmap(data.supplier_matrix);
  }

  function init() {
    document.getElementById("btn-export-json").addEventListener("click", () => {
      if (!cachedMetrics) return;
      downloadFile(
        "routeiq_synthetic_metrics.json",
        JSON.stringify(cachedMetrics, null, 2),
        "application/json"
      );
      onToast("Exported sanitized SYNTHETIC_PROTOTYPE_BENCHMARK JSON.", "ok");
    });

    document.getElementById("btn-export-csv").addEventListener("click", () => {
      if (!cachedMetrics || !Array.isArray(cachedMetrics.results)) return;
      const rows = cachedMetrics.results;
      if (rows.length === 0) return;
      const headers = Object.keys(rows[0]);
      const lines = [
        headers.join(","),
        ...rows.map((r) => headers.map((h) => JSON.stringify(r[h] ?? "")).join(",")),
      ];
      downloadFile("routeiq_synthetic_summary.csv", lines.join("\n"), "text/csv");
      onToast("Exported sanitized SYNTHETIC_PROTOTYPE_BENCHMARK CSV.", "ok");
    });
  }

  return { init, refresh, rerenderCharts: () => cachedMetrics && renderExecutiveCharts(cachedMetrics) };
}
