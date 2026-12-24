/**
 * Admin Multi-Supplier Inspectors Controller (Phase 3.6B, 3.6C, 3.6E, 3.6F).
 * Powers Property Matching (+ Review), Room Matching, Sightseeing Matching,
 * Content Enrichment, Image Enrichment, and Customer Listing Ranking Inspectors.
 */

import { api } from "./api-client.js";

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function createAdminPhase36Controller({ onToast }) {
  let activeTab = "property-matching";

  async function loadTab(tabName = activeTab) {
    activeTab = tabName;
    document.querySelectorAll(".p36-admin-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.p36Tab === activeTab);
    });
    const host = document.getElementById("admin-phase36-host");
    if (!host) return;
    host.innerHTML = `<p class="muted">Loading ${esc(activeTab.replace(/-/g, " "))}...</p>`;

    if (activeTab === "property-matching") {
      const res = await api.adminPropertyMatching();
      if (!res.ok) {
        host.innerHTML = `<p class="muted">Administrator login required to inspect property matching.</p>`;
        return;
      }
      const { summary, pair_results: pairs } = res.data;
      host.innerHTML = `
        <div class="row-actions" style="margin-bottom:0.75rem;">
          <span class="badge badge-info">Raw Supplier Records: ${summary.raw_supplier_records}</span>
          <span class="badge badge-success">Canonical Properties: ${summary.canonical_property_count}</span>
          <span class="badge badge-warning">Duplicates Consolidated: ${summary.duplicates_consolidated}</span>
          <span class="badge badge-success">Eval Exact Accuracy: ${summary.eval_exact_accuracy_pct}%</span>
        </div>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>Supplier Property Names</th><th>Normalized Names</th><th>Addr Sim</th><th>Geo Dist</th><th>Confidence</th><th>Decision</th><th>Canonical ID</th><th>Decision Reason</th><th>Action</th>
              </tr>
            </thead>
            <tbody>
              ${pairs
                .map((p) => {
                  const badgeCls = p.decision === "MATCHED" ? "badge-success" : p.decision === "REVIEW_REQUIRED" ? "badge-warning" : "badge-neutral";
                  return `<tr>
                    <td><strong>${esc(p.name_a)}</strong> (${esc(p.supplier_a)})<br/>vs <strong>${esc(p.name_b)}</strong> (${esc(p.supplier_b)})</td>
                    <td><code>${esc(p.normalized_name_a)}</code><br/><code>${esc(p.normalized_name_b)}</code></td>
                    <td class="mono-num">${(p.address_similarity * 100).toFixed(0)}%</td>
                    <td class="mono-num">${p.distance_km !== null ? `${p.distance_km} km` : "Missing"}</td>
                    <td class="mono-num"><strong>${(p.confidence_score * 100).toFixed(1)}%</strong></td>
                    <td><span class="badge ${badgeCls}">${esc(p.decision)}</span></td>
                    <td><code>${esc(p.canonical_hotel_id || "—")}</code></td>
                    <td style="font-size:0.78rem;">${esc(p.decision_reason)}</td>
                    <td>${
                      p.decision === "REVIEW_REQUIRED"
                        ? `<button type="button" class="btn btn-ghost btn-sm btn-approve-prop" data-sup="${esc(p.supplier_b)}" data-spid="${esc(p.record_b_key.split(":")[1] || p.record_b_key)}" data-name="${esc(p.name_b)}" data-norm="${esc(p.normalized_name_b)}">Approve</button>`
                        : "—"
                    }</td>
                  </tr>`;
                })
                .join("")}
            </tbody>
          </table>
        </div>
      `;
      host.querySelectorAll(".btn-approve-prop").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const r = await api.adminReviewPropertyMatch({
            supplier_id: btn.dataset.sup,
            supplier_property_id: btn.dataset.spid,
            property_name: btn.dataset.name,
            normalized_name: btn.dataset.norm,
            canonical_hotel_id: "CAN_HTL_REVIEWED",
            decision: "ADMIN_APPROVED",
            reason: "Approved via Admin Property Matching Inspector",
          });
          if (r.ok) {
            btn.textContent = "Approved";
            btn.disabled = true;
            onToast("Non-destructive canonical mapping recorded.", "ok");
          }
        });
      });
    } else if (activeTab === "room-matching") {
      const res = await api.adminRoomMatching();
      if (!res.ok) return;
      const { core_fields: core, extended_policy_fields: ext, verified_safety_summary: sum, pair_explanations: exps } = res.data;
      host.innerHTML = `
        <div class="row-actions" style="margin-bottom:0.7rem;">
          <span class="badge badge-success">${esc(sum)}</span>
        </div>
        <p style="font-size:0.8rem;margin:0 0 0.5rem;"><strong>14 Core Hard Fields:</strong> ${core.map((f) => `<code>${esc(f)}</code>`).join(" ")}</p>
        <p style="font-size:0.8rem;margin:0 0 0.75rem;"><strong>Extended Commercial Policy Fields:</strong> ${ext.map((f) => `<code>${esc(f)}</code>`).join(" ")}</p>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Room Offer Pair</th><th>Hard Gate</th><th>Negation / Tier</th><th>Sim</th><th>Decision</th><th>Explanation</th></tr></thead>
            <tbody>
              ${exps
                .map(
                  (e) => `<tr>
                    <td><strong>${esc(e.room_a)}</strong> (${esc(e.supplier_a)})<br/>vs <strong>${esc(e.room_b)}</strong> (${esc(e.supplier_b)})</td>
                    <td><span class="badge ${e.hard_gate_passed ? "badge-success" : "badge-crimson"}">${e.hard_gate_passed ? "PASS" : "BLOCKED"}</span></td>
                    <td><span class="badge ${e.structural_guard_passed ? "badge-success" : "badge-crimson"}">${e.structural_guard_passed ? "PASS" : "BLOCKED"}</span></td>
                    <td class="mono-num">${(e.semantic_similarity * 100).toFixed(0)}%</td>
                    <td><span class="badge ${e.decision === "EQUIVALENT" ? "badge-success" : "badge-warning"}">${esc(e.decision)}</span></td>
                    <td style="font-size:0.78rem;">${esc(e.explanation)}</td>
                  </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      `;
    } else if (activeTab === "sightseeing-matching") {
      const res = await api.adminSightseeingMatching();
      if (!res.ok) return;
      const d = res.data;
      host.innerHTML = `
        <div class="row-actions" style="margin-bottom:0.75rem;">
          <span class="badge badge-info">Sample Raw Offers: ${d.raw_offer_count}</span>
          <span class="badge badge-success">Consolidated Product Groups: ${d.consolidated_group_count}</span>
          <span class="badge badge-warning">Equivalent Offers Merged: ${d.equivalent_offers_merged}</span>
        </div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Offer Pair</th><th>Stage A (Attraction)</th><th>Stage B (Commercial)</th><th>Duration</th><th>Decision</th><th>Explanation</th></tr></thead>
            <tbody>
              ${(d.pair_decisions || [])
                .slice(0, 14)
                .map(
                  (p) => `<tr>
                    <td><code>${esc(p.offer_a_id)}</code> vs <code>${esc(p.offer_b_id)}</code></td>
                    <td><span class="badge ${p.stage_a_same_attraction ? "badge-success" : "badge-neutral"}">${p.stage_a_same_attraction ? "SAME" : "DIFF"}</span></td>
                    <td><span class="badge ${p.stage_b_commercial_compatible ? "badge-success" : "badge-crimson"}">${p.stage_b_commercial_compatible ? "COMPAT" : "BLOCKED"}</span></td>
                    <td class="mono-num">${p.duration_a_minutes}m vs ${p.duration_b_minutes}m</td>
                    <td><span class="badge ${p.decision === "MATCHED" ? "badge-success" : "badge-warning"}">${esc(p.decision)}</span></td>
                    <td style="font-size:0.77rem;">${esc(p.explanation)}</td>
                  </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      `;
    } else if (activeTab === "content-enrichment") {
      const res = await api.adminContentEnrichment();
      if (!res.ok) return;
      const examples = res.data.examples || [];
      host.innerHTML = examples
        .map((ex) => {
          const rows = Object.entries(ex.fields || {})
            .map(([k, v]) => {
              const cls = v.status === "VERIFIED" ? "badge-success" : v.status === "CONFLICTING" ? "badge-crimson" : v.status === "KNOWN" ? "badge-info" : "badge-neutral";
              const disp = v.status === "CONFLICTING" ? JSON.stringify(v.observed_values) : Array.isArray(v.value) ? `${v.value.length} image(s)` : typeof v.value === "object" && v.value ? JSON.stringify(v.value) : String(v.value ?? "UNKNOWN");
              return `<tr><td><strong>${esc(k)}</strong></td><td><span class="badge ${cls}">${esc(v.status)}</span></td><td style="font-size:0.78rem;">${esc(disp)}</td><td>${esc((v.sources || []).join(", ") || "—")}</td></tr>`;
            })
            .join("");
          return `
            <div class="elevated-box" style="margin-bottom:0.85rem;">
              <div class="row-actions" style="justify-content:space-between;margin-bottom:0.5rem;">
                <div><strong>${esc(ex.property_name)}</strong> (<code>${esc(ex.canonical_hotel_id)}</code> · ${ex.supplier_count} suppliers)</div>
                <div class="row-actions">
                  <span class="badge badge-neutral">Before: ${ex.completeness_before.avg_numerator}/${ex.completeness_before.denominator} (${(ex.completeness_before.score * 100).toFixed(1)}%)</span>
                  <span class="badge badge-success">After: ${ex.completeness_after.numerator}/${ex.completeness_after.denominator} (${(ex.completeness_after.score * 100).toFixed(1)}%)</span>
                  <span class="badge badge-warning">Delta: +${(ex.improvement_delta * 100).toFixed(1)} pp</span>
                </div>
              </div>
              <div class="table-wrap"><table class="data-table"><thead><tr><th>Attribute</th><th>Provenance Status</th><th>Consolidated Value</th><th>Source Suppliers</th></tr></thead><tbody>${rows}</tbody></table></div>
            </div>
          `;
        })
        .join("");
    } else if (activeTab === "image-enrichment") {
      const res = await api.adminImageEnrichment();
      if (!res.ok) return;
      const d = res.data;
      host.innerHTML = `
        <div class="row-actions" style="margin-bottom:0.75rem;">
          <span class="badge badge-info">Input Assets: ${d.total_input_assets}</span>
          <span class="badge badge-success">Valid: ${d.valid_assets}</span>
          <span class="badge badge-warning">Exact SHA-256 Dups: ${d.exact_duplicate_count}</span>
          <span class="badge badge-warning">Perceptual dHash Near-Dups: ${d.near_duplicate_count}</span>
          <span class="badge badge-crimson">Low Quality / Missing: ${d.low_quality_count}</span>
        </div>
        <p class="muted" style="font-size:0.8rem;margin:0 0 0.7rem;">${esc(d.policy_note)}</p>
        <div class="grid-3" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:0.75rem;">
          ${Object.entries(d.galleries || {})
            .map(
              ([cat, imgs]) => `
            <div class="elevated-box">
              <span class="badge badge-info" style="margin-bottom:0.4rem;">${esc(cat.toUpperCase())} (${imgs.length})</span>
              ${imgs
                .map(
                  (im) => `<div style="margin-top:0.35rem;">
                    <img src="${esc(im.web_url)}" alt="${esc(cat)} representative asset" style="width:100%;height:105px;object-fit:cover;border-radius:8px;border:1px solid var(--border);" />
                    <div class="muted" style="font-size:0.72rem;margin-top:0.2rem;">${esc(im.asset_id)} · ${im.width}×${im.height} (${esc(im.format)}) · ${esc(im.source_attribution)}</div>
                  </div>`
                )
                .join("")}
            </div>`
            )
            .join("")}
        </div>
      `;
    } else if (activeTab === "ranking-inspector") {
      const res = await api.adminRankingInspector("recommended");
      if (!res.ok) return;
      const d = res.data;
      host.innerHTML = `
        <div class="row-actions" style="margin-bottom:0.65rem;">
          <span class="badge badge-success">Stage 1 Eligible: ${d.eligible_count}</span>
          <span class="badge badge-crimson">Stage 1 Excluded (Unavailable): ${d.excluded_count}</span>
          <span class="badge badge-warning">Experimental Weights: Rel 0.30 · Price 0.25 · Sup 0.20 · Content 0.15 · Rating 0.10</span>
        </div>
        <p class="muted" style="font-size:0.78rem;margin:0 0 0.65rem;">${esc(d.weights_note)}</p>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Rank</th><th>Product</th><th>Total Payable</th><th>Score</th><th>Normalized Features (Rel/Price/Sup/Comp/Rating)</th><th>Effective Weights</th><th>Why Recommended?</th></tr></thead>
            <tbody>
              ${(d.ranked || [])
                .map((r) => {
                  const nf = r.normalized_features;
                  const ew = r.effective_weights;
                  return `<tr>
                    <td><strong>#${r.rank}</strong></td>
                    <td>${esc(r.title)}</td>
                    <td class="mono-num">₹${(r.total_price_minor / 100).toLocaleString("en-IN")}</td>
                    <td class="mono-num"><strong>${(r.listing_score * 100).toFixed(1)}</strong></td>
                    <td style="font-size:0.75rem;">${nf.search_relevance} / ${nf.price_competitiveness} / ${nf.supplier_reliability} / ${nf.content_completeness} / ${nf.verified_guest_rating ?? "MISSING"}</td>
                    <td style="font-size:0.75rem;">${ew.search_relevance} / ${ew.price_competitiveness} / ${ew.supplier_reliability} / ${ew.content_completeness} / ${ew.verified_guest_rating}</td>
                    <td style="font-size:0.77rem;">${esc((r.why_recommended || []).join("; "))}</td>
                  </tr>`;
                })
                .join("")}
            </tbody>
          </table>
        </div>
      `;
    }
  }

  function init() {
    document.querySelectorAll(".p36-admin-tab").forEach((btn) => {
      btn.addEventListener("click", () => loadTab(btn.dataset.p36Tab));
    });
  }

  return { init, loadTab };
}
