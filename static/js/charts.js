/**
 * Chart.js visual renderers with graceful offline HTML table fallback.
 */

let strategiesChart = null;
let ablationsChart = null;

function renderOfflineFallback(elId, headers, rows) {
  const box = document.getElementById(elId);
  if (!box) return;
  box.hidden = false;
  const ths = headers.map((h) => `<th>${h}</th>`).join("");
  const trs = rows
    .map((r) => `<tr>${r.map((cell) => `<td>${cell}</td>`).join("")}</tr>`)
    .join("");
  box.innerHTML = `<div class="table-wrap"><table class="data-table"><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table></div>`;
}

export function renderExecutiveCharts(metricsData) {
  const baselines = metricsData.baselines || {};
  const bKeys = Object.keys(baselines);
  const bCallsSaved = bKeys.map((k) => baselines[k].pillars.business.supplier_calls_saved_pct.mean);
  const bP95 = bKeys.map((k) => baselines[k].pillars.performance.search_p95_latency_ms.mean);

  const ablMap = {
    routeiq_full: baselines.routeiq_full,
    ...(baselines.routeiq_decaying_eps ? { routeiq_decaying_eps: baselines.routeiq_decaying_eps } : {}),
    ...(metricsData.ablation_details || {}),
  };
  const aKeys = Object.keys(ablMap).filter((k) => ablMap[k]);
  const aProfit = aKeys.map(
    (k) =>
      ablMap[k].extended?.realised_profit_per_1k_searches?.mean ??
      ablMap[k].pillars.business.expected_net_contribution_per_1k_searches.mean
  );
  const aProfitCi = aKeys.map((k) => {
    const obj =
      ablMap[k].extended?.realised_profit_per_1k_searches ??
      ablMap[k].pillars.business.expected_net_contribution_per_1k_searches;
    return `[${obj.ci95_low.toFixed(0)}, ${obj.ci95_high.toFixed(0)}]`;
  });
  const aFailover = aKeys.map(
    (k) => ablMap[k].pillars.engineering.failover_recovery_rate_pct.mean
  );

  // Graceful offline fallback if Chart.js CDN did not load
  if (typeof window.Chart === "undefined") {
    renderOfflineFallback(
      "chart-strategies-fallback",
      ["Strategy", "Calls Saved %", "Search p95 (ms)"],
      bKeys.map((k, i) => [k, `${bCallsSaved[i].toFixed(1)}%`, `${bP95[i].toFixed(0)} ms`])
    );
    renderOfflineFallback(
      "chart-ablations-fallback",
      ["Variant", "Realised Profit / 1k", "95% CI", "Failover Recovery %"],
      aKeys.map((k, i) => [k, aProfit[i].toFixed(0), aProfitCi[i], `${aFailover[i].toFixed(1)}%`])
    );
    return;
  }

  const textColor =
    document.documentElement.dataset.theme === "light" ? "#334155" : "#94A3B8";
  const gridColor =
    document.documentElement.dataset.theme === "light"
      ? "rgba(15,23,42,0.08)"
      : "rgba(255,255,255,0.06)";

  const ctx1 = document.getElementById("chart-strategies");
  if (ctx1) {
    if (strategiesChart) strategiesChart.destroy();
    strategiesChart = new window.Chart(ctx1, {
      type: "bar",
      data: {
        labels: bKeys,
        datasets: [
          {
            label: "Calls Saved (%)",
            data: bCallsSaved,
            backgroundColor: "rgba(225, 29, 72, 0.85)",
            borderRadius: 6,
            yAxisID: "y",
          },
          {
            label: "Search p95 Latency (ms)",
            data: bP95,
            backgroundColor: "rgba(56, 189, 248, 0.78)",
            borderRadius: 6,
            yAxisID: "y1",
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { labels: { color: textColor } },
        },
        scales: {
          x: { ticks: { color: textColor }, grid: { color: gridColor } },
          y: {
            position: "left",
            ticks: { color: textColor },
            grid: { color: gridColor },
            title: { display: true, text: "Calls Saved %", color: "#FB436B" },
          },
          y1: {
            position: "right",
            ticks: { color: textColor },
            grid: { drawOnChartArea: false },
            title: { display: true, text: "p95 Latency (ms)", color: "#38BDF8" },
          },
        },
      },
    });
  }

  const ctx2 = document.getElementById("chart-ablations");
  if (ctx2) {
    if (ablationsChart) ablationsChart.destroy();
    ablationsChart = new window.Chart(ctx2, {
      type: "bar",
      data: {
        labels: aKeys,
        datasets: [
          {
            label: "Realised Profit / 1k (Mean)",
            data: aProfit,
            backgroundColor: "rgba(245, 158, 11, 0.82)",
            borderRadius: 6,
            yAxisID: "y",
          },
          {
            label: "Failover Recovery (%)",
            data: aFailover,
            backgroundColor: "rgba(34, 197, 94, 0.78)",
            borderRadius: 6,
            yAxisID: "y1",
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { labels: { color: textColor } },
          tooltip: {
            callbacks: {
              afterLabel: (ctx) =>
                ctx.datasetIndex === 0 ? `95% CI: ${aProfitCi[ctx.dataIndex]}` : "",
            },
          },
        },
        scales: {
          x: { ticks: { color: textColor }, grid: { color: gridColor } },
          y: {
            position: "left",
            ticks: { color: textColor },
            grid: { color: gridColor },
            title: { display: true, text: "Realised Profit / 1k", color: "#F59E0B" },
          },
          y1: {
            position: "right",
            min: 0,
            max: 110,
            ticks: { color: textColor },
            grid: { drawOnChartArea: false },
            title: { display: true, text: "Failover Recovery %", color: "#22C55E" },
          },
        },
      },
    });
  }
}
