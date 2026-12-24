/**
 * Transit Corridor Stopover Search Controller.
 * Connects to POST /api/corridor-search, renders interactive Leaflet OSM Dark Map
 * with route polyline, toggleable buffer overlay, junction markers, clickable 1★–5★
 * hotel pins, interactive junction checkboxes, and Book Stopover checkout flow.
 */

import { api } from "./api-client.js";

const MEAL_LABELS = {
  RO: "Room Only",
  BB: "Breakfast Included",
  HB: "Half Board",
  FB: "Full Board",
  AI: "All Inclusive",
};

const OSM_TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const OSM_ATTRIBUTION =
  '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors';

function fmtINR(v) {
  return "₹" + Number(v || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 });
}

function fmtDuration(mins) {
  const m = Math.max(0, Math.round(Number(mins || 0)));
  const h = Math.floor(m / 60);
  const rem = m % 60;
  return h > 0 ? `${h}h ${rem}m` : `${rem}m`;
}

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function cleanDisplayAddress(raw) {
  return String(raw || "")
    .replace(/([a-z])([A-Z])/g, "$1, $2")
    .replace(/\s*,\s*,+/g, ", ")
    .replace(/\s+/g, " ")
    .trim();
}

function buildRouteFallbackSvg(route, junctions) {
  const poly = route?.polyline || [];
  if (poly.length < 2) return "";
  const lats = poly.map((p) => p[0]);
  const lons = poly.map((p) => p[1]);
  const minLat = Math.min(...lats);
  const maxLat = Math.max(...lats);
  const minLon = Math.min(...lons);
  const maxLon = Math.max(...lons);
  const spanLat = Math.max(0.05, maxLat - minLat);
  const spanLon = Math.max(0.05, maxLon - minLon);

  const w = 640;
  const h = 240;
  const pad = 28;
  const toX = (lon) => pad + ((lon - minLon) / spanLon) * (w - pad * 2);
  const toY = (lat) => h - pad - ((lat - minLat) / spanLat) * (h - pad * 2);

  const pts = poly.map((p) => `${toX(p[1]).toFixed(1)},${toY(p[0]).toFixed(1)}`).join(" ");
  const jMarks = (junctions || [])
    .map((j) => {
      const cx = toX(j.lon).toFixed(1);
      const cy = toY(j.lat).toFixed(1);
      return `<circle cx="${cx}" cy="${cy}" r="5.5" fill="#38BDF8" stroke="#080B12" stroke-width="2" />
              <text x="${cx}" y="${(Number(cy) - 10).toFixed(1)}" text-anchor="middle" fill="#F8FAFC" font-size="11" font-family="Inter,sans-serif">${esc(j.junction)}</text>`;
    })
    .join("");

  return `
    <svg viewBox="0 0 ${w} ${h}" class="route-fallback-svg" role="img" aria-label="Route outline from ${esc(route.origin.name)} to ${esc(route.destination.name)}">
      <rect width="${w}" height="${h}" rx="10" fill="#0D111B" />
      <polyline points="${pts}" fill="none" stroke="#14B8A6" stroke-width="7" stroke-opacity="0.3" stroke-linecap="round" stroke-linejoin="round" />
      <polyline points="${pts}" fill="none" stroke="#E11D48" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" />
      ${jMarks}
    </svg>
  `;
}

export function createCorridorController({ onSelectCheckout, onToast }) {
  const state = {
    initialized: false,
    hasLoadedOnce: false,
    lastData: null,
    selectedJunctions: new Set(),
    showBuffer: true,
    tileFailed: false,
    tileErrorCount: 0,
    map: null,
    tileLayer: null,
    routeLayer: null,
    bufferLayer: null,
    junctionLayer: null,
    hotelLayer: null,
    lastBounds: null,
  };

  function showRouteFallback(reasonText = "Map tiles are temporarily unavailable. Showing route outline and stop list.") {
    const canvas = document.getElementById("corridor-map-canvas");
    const fb = document.getElementById("corridor-map-fallback");
    if (!canvas || !fb) return;
    canvas.hidden = true;
    fb.hidden = false;
    const data = state.lastData;
    if (!data) {
      fb.innerHTML = `<p class="muted">${esc(reasonText)}</p>`;
      return;
    }
    const route = data.route;
    const junctions = data.junctions || [];
    fb.innerHTML = `
      <div class="route-fallback-box">
        <div class="rfb-header">
          <div>
            <strong>${esc(route.origin.name)} &rarr; ${esc(route.destination.name)}</strong>
            <span class="muted"> · ${route.distance_km} km · Est. ${fmtDuration(route.duration_min)}</span>
          </div>
          <span class="badge badge-warning">Offline / Fallback Route View</span>
        </div>
        <p class="muted" style="margin:0.25rem 0 0.75rem;font-size:0.78rem;">${esc(reasonText)}</p>
        ${buildRouteFallbackSvg(route, junctions)}
        <div class="rfb-stops">
          ${junctions
            .map(
              (j) => `
            <div class="rfb-stop-item">
              <strong>${esc(j.junction)}</strong>
              <span class="mono-num">KM ${Math.round(j.km_from_origin)}</span>
              <span class="badge badge-info">${j.shown_count ?? j.hotel_count} stays</span>
            </div>
          `
            )
            .join("")}
        </div>
      </div>
    `;
  }

  function ensureMap() {
    if (typeof window.L === "undefined" || state.tileFailed) {
      showRouteFallback();
      return null;
    }

    document.getElementById("corridor-map-canvas").hidden = false;
    document.getElementById("corridor-map-fallback").hidden = true;

    if (!state.map) {
      state.map = window.L.map("corridor-map-canvas", {
        zoomControl: true,
        scrollWheelZoom: true,
      }).setView([15.2, 77.9], 6);

      state.tileLayer = window.L.tileLayer(OSM_TILES, {
        maxZoom: 18,
        attribution: OSM_ATTRIBUTION,
      }).addTo(state.map);

      state.tileLayer.on("tileerror", () => {
        state.tileErrorCount += 1;
        if (state.tileErrorCount >= 4 && !state.tileFailed) {
          state.tileFailed = true;
          showRouteFallback("Map tile server unreachable. Displaying verified route geometry and stopover summary.");
        }
      });

      state.bufferLayer = window.L.layerGroup().addTo(state.map);
      state.routeLayer = window.L.layerGroup().addTo(state.map);
      state.junctionLayer = window.L.layerGroup().addTo(state.map);
      state.hotelLayer = window.L.layerGroup().addTo(state.map);
    }
    return state.map;
  }

  function refreshTileTheme() {
    // Dark theme tint is handled cleanly via CSS on .leaflet-tile-pane without hiding attribution.
  }

  function resizeMap() {
    if (!state.map) return;
    setTimeout(() => {
      state.map.invalidateSize();
    }, 180);
  }

  async function populateCityDatalist() {
    const dl = document.getElementById("corridor-city-list");
    if (!dl) return;
    const res = await api.getHotels();
    const cities =
      res.ok && Array.isArray(res.data?.cities)
        ? res.data.cities
        : [
            "Bengaluru", "Hyderabad", "Anantapur", "Kurnool", "Goa",
            "Mumbai", "Pune", "Lonavala", "Chennai", "Vellore",
            "Jaipur", "Agra", "Kochi", "Kolkata", "Dubai", "Singapore",
          ];
    dl.innerHTML = cities.map((c) => `<option value="${esc(c)}"></option>`).join("");
  }

  function getVisibleHotels() {
    if (!state.lastData || !Array.isArray(state.lastData.hotels)) return [];
    const sortVal = document.getElementById("corridor-sort")?.value || "km";
    const list = state.lastData.hotels.filter((h) => state.selectedJunctions.has(h.junction));

    if (sortVal === "price") {
      list.sort((a, b) => a.total_price - b.total_price || a.corridor_km - b.corridor_km);
    } else if (sortVal === "ev") {
      list.sort((a, b) => b.ev_score - a.ev_score || a.total_price - b.total_price);
    } else if (sortVal === "stars") {
      list.sort((a, b) => b.star_rating - a.star_rating || a.total_price - b.total_price);
    } else {
      list.sort((a, b) => a.corridor_km - b.corridor_km || a.detour_km - b.detour_km);
    }
    return list;
  }

  function renderRoutingSummary(data) {
    const selCount = data.routing?.selected_suppliers?.length ?? 5;
    const totalSup = 16;
    const incompat = data.dedup?.incompatible_merge_count ?? 0;
    const merged = data.dedup?.true_duplicate_count ?? 0;
    const src = data.route?.route_source === "osrm_highway" ? "OSRM Highway" : "Corridor Fallback";

    document.getElementById("corridor-sup-pill").textContent = `${totalSup} → ${selCount} Suppliers`;
    document.getElementById("corridor-source-pill").textContent = src;
    document.getElementById("corridor-routing-meta").textContent =
      `Evaluated ${selCount} of ${totalSup} suppliers · ${incompat} Incompatible Merges · ${merged} Duplicates Merged · ${data.route.distance_km} km (${fmtDuration(data.route.duration_min)})`;
  }

  function renderJunctionCheckboxes(data) {
    const container = document.getElementById("corridor-junction-list");
    const junctions = data.junctions || [];
    if (!junctions.length) {
      container.innerHTML = `<p class="muted">No stopover junctions found within ${data.buffer_km} km. Try widening the buffer radius.</p>`;
      return;
    }

    container.innerHTML = junctions
      .map((j, idx) => {
        const checked = state.selectedJunctions.has(j.junction) ? "checked" : "";
        const roleTag =
          idx === 0
            ? "Origin"
            : idx === junctions.length - 1
            ? "Dest"
            : `Stop ${idx}`;
        return `
          <label class="junction-item">
            <input type="checkbox" class="junc-cb" value="${esc(j.junction)}" ${checked} />
            <div class="junc-info">
              <div class="junc-title-row">
                <strong>${esc(j.junction)}</strong>
                <span class="junc-km mono-num">KM ${Math.round(j.km_from_origin)}</span>
              </div>
              <span class="junc-sub">${esc(roleTag)} · ${esc(j.state || "")}</span>
            </div>
            <span class="junc-count-pill">${j.shown_count ?? j.hotel_count}</span>
          </label>
        `;
      })
      .join("");

    container.querySelectorAll(".junc-cb").forEach((cb) => {
      cb.addEventListener("change", () => {
        if (cb.checked) {
          state.selectedJunctions.add(cb.value);
        } else {
          state.selectedJunctions.delete(cb.value);
        }
        renderMapLayers(false);
        renderHotelGrid();
      });
    });
  }

  function renderMapLayers(fitBounds = true) {
    const data = state.lastData;
    if (!data) return;

    const visibleHotels = getVisibleHotels();
    const route = data.route;

    document.getElementById("corridor-map-title").textContent =
      `${route.origin.name} → ${route.destination.name} (${route.distance_km} km · ~${fmtDuration(route.duration_min)})`;
    document.getElementById("corridor-map-subtitle").textContent =
      `${visibleHotels.length} stopover stays shown within ${data.buffer_km} km buffer · ${data.junctions.length} highway junctions`;

    const map = ensureMap();
    if (!map) {
      showRouteFallback();
      return;
    }

    state.bufferLayer.clearLayers();
    state.routeLayer.clearLayers();
    state.junctionLayer.clearLayers();
    state.hotelLayer.clearLayers();

    const poly = route.polyline || [];
    if (poly.length >= 2) {
      // Optional translucent buffer corridor overlay
      if (state.showBuffer) {
        window.L.polyline(poly, {
          color: "#14B8A6",
          weight: Math.max(18, Math.min(44, Math.round(data.buffer_km * 1.1))),
          opacity: 0.14,
          lineCap: "round",
          lineJoin: "round",
        }).addTo(state.bufferLayer);

        (data.junctions || []).forEach((j) => {
          if (!state.selectedJunctions.has(j.junction)) return;
          window.L.circle([j.lat, j.lon], {
            radius: data.buffer_km * 1000,
            color: "#14B8A6",
            weight: 1,
            opacity: 0.35,
            fillColor: "#14B8A6",
            fillOpacity: 0.06,
            dashArray: "4 6",
          }).addTo(state.bufferLayer);
        });
      }

      // Outer teal glow + inner crimson route line
      window.L.polyline(poly, {
        color: "#14B8A6",
        weight: 8,
        opacity: 0.35,
      }).addTo(state.routeLayer);

      const mainLine = window.L.polyline(poly, {
        color: "#E11D48",
        weight: 3.5,
        opacity: 0.95,
      }).addTo(state.routeLayer);

      state.lastBounds = mainLine.getBounds();
    }

    // Junction markers
    (data.junctions || []).forEach((j) => {
      const isSelected = state.selectedJunctions.has(j.junction);
      const jIcon = window.L.divIcon({
        className: `corridor-junc-pin ${isSelected ? "active" : "dim"}`,
        html: `<span>${esc(j.junction)} · ${Math.round(j.km_from_origin)} km</span>`,
        iconSize: null,
      });
      const jm = window.L.marker([j.lat, j.lon], { icon: jIcon, zIndexOffset: 300 }).addTo(
        state.junctionLayer
      );
      jm.bindTooltip(
        `${j.junction} (${j.shown_count ?? j.hotel_count} stays · KM ${Math.round(j.km_from_origin)})`,
        { direction: "top" }
      );
    });

    // Clickable 1★–5★ hotel pins
    visibleHotels.forEach((h) => {
      const isLuxury = h.star_rating >= 4;
      const pinColor = isLuxury ? "#F59E0B" : "#22C55E";
      const marker = window.L.circleMarker([h.lat, h.lon], {
        radius: isLuxury ? 7.5 : 6,
        color: "#080B12",
        weight: 1.5,
        fillColor: pinColor,
        fillOpacity: 0.92,
      }).addTo(state.hotelLayer);

      const popupEl = document.createElement("div");
      popupEl.className = "corridor-map-popup";
      popupEl.innerHTML = `
        <div class="cmp-top">
          <strong>${esc(h.hotel_name)}</strong>
          <span class="cmp-stars">${h.star_rating}★</span>
        </div>
        <div class="cmp-meta">${esc(h.junction)} · KM ${Math.round(h.corridor_km)} · ${h.detour_km} km detour</div>
        <div class="cmp-meta">${esc(MEAL_LABELS[h.meal_plan] || h.meal_plan)} · ${h.refundable ? `Free Cancel (${h.cancel_deadline_hrs}h)` : "Non-Ref"}</div>
        <div class="cmp-bottom">
          <strong>${fmtINR(h.total_price)}</strong>
          <button type="button" class="btn btn-primary btn-sm cmp-book-btn">Book Stopover &rarr;</button>
        </div>
      `;
      popupEl.querySelector(".cmp-book-btn").addEventListener("click", () => {
        onSelectCheckout(h);
      });
      marker.bindPopup(popupEl, { maxWidth: 260 });
    });

    if (fitBounds && state.lastBounds) {
      setTimeout(() => {
        state.map.invalidateSize();
        state.map.fitBounds(state.lastBounds, { padding: [36, 36], maxZoom: 11 });
      }, 80);
    }
  }

  function renderHotelGrid() {
    const grid = document.getElementById("corridor-hotel-grid");
    const heading = document.getElementById("corridor-results-heading");
    const sub = document.getElementById("corridor-results-sub");

    const hotels = getVisibleHotels();
    const totalJuncs = state.selectedJunctions.size;
    heading.textContent = `${hotels.length} Corridor Stopover Stays`;
    sub.textContent = state.lastData
      ? `${state.lastData.route.origin.name} → ${state.lastData.route.destination.name} · ${totalJuncs} junction(s) active · 16 → ${state.lastData.routing.selected_suppliers.length} suppliers evaluated`
      : "Run a corridor search to explore stopovers.";

    if (!hotels.length) {
      grid.innerHTML = `
        <div class="card panel" style="grid-column: 1 / -1;">
          <h3>No stopover hotels match the selected junctions</h3>
          <p class="muted">Try increasing the corridor buffer radius (up to 50 km), widening the star filter, or enabling more junctions.</p>
        </div>
      `;
      return;
    }

    grid.innerHTML = hotels
      .map((h) => {
        const srcBadge =
          h.data_source === "KAGGLE_TBO_CURATED"
            ? `<span class="badge badge-info">Catalog Property</span>`
            : `<span class="badge badge-neutral">Synthetic Seed</span>`;
        const cancelBadge = h.refundable
          ? `<span class="badge badge-success">Free Cancel ${h.cancel_deadline_hrs}h</span>`
          : `<span class="badge badge-crimson">Non-Refundable</span>`;
        const facTags = [
          h.facilities?.food ? "Dining Available" : null,
          h.facilities?.spa ? "Spa" : null,
          h.facilities?.pool ? "Pool" : null,
        ].filter(Boolean);

        return `
          <article class="card corridor-hotel-card" data-code="${esc(h.hotel_code)}">
            <div class="chc-head">
              <div class="chc-badges">
                <span class="star-badge" aria-label="${h.star_rating} out of 5 stars">${h.star_rating}★</span>
                ${srcBadge}
              </div>
              <span class="badge badge-success">${h.total_suppliers} &rarr; ${h.compared_suppliers_count} Suppliers</span>
            </div>

            <div class="chc-body">
              <h4 title="${esc(h.hotel_name)}">${esc(h.hotel_name)}</h4>
              <p class="chc-loc">
                <strong>${esc(h.junction)}</strong>
                <span class="mono-num">· KM ${Math.round(h.corridor_km)}</span>
                <span class="muted">(${h.detour_km} km off route)</span>
              </p>
              <p class="chc-addr muted">${esc(cleanDisplayAddress(h.address))}</p>

              <div class="chips-row">
                <span class="chip">${esc(MEAL_LABELS[h.meal_plan] || h.meal_plan)}</span>
                ${cancelBadge}
                ${facTags.map((f) => `<span class="chip">${f}</span>`).join("")}
              </div>
            </div>

            <div class="chc-footer">
              <div>
                <div class="chc-price mono-num">${fmtINR(h.total_price)}</div>
                <div class="price-sub">${fmtINR(h.per_night_price)} / night · ${h.nights}N · ${h.reliability_pct}% rel.</div>
              </div>
              <button type="button" class="btn btn-primary btn-sm btn-book-stopover">Book Stopover &rarr;</button>
            </div>
          </article>
        `;
      })
      .join("");

    grid.querySelectorAll(".corridor-hotel-card").forEach((card) => {
      const code = card.dataset.code;
      const hotel = hotels.find((item) => item.hotel_code === code);
      if (!hotel) return;
      card.querySelector(".btn-book-stopover").addEventListener("click", () => {
        onSelectCheckout(hotel);
      });
    });
  }

  async function runSearch() {
    const origin = document.getElementById("corridor-origin").value.trim();
    const destination = document.getElementById("corridor-destination").value.trim();
    const buffer_km = Number(document.getElementById("corridor-buffer").value || 25);
    const min_stars = Number(document.getElementById("corridor-min-stars").value || 1);
    const max_stars = Number(document.getElementById("corridor-max-stars").value || 5);
    const guests = Number(document.getElementById("corridor-guests").value || 2);
    const checkin = document.getElementById("corridor-checkin").value;
    const checkout = document.getElementById("corridor-checkout").value;

    if (min_stars > max_stars) {
      onToast("Min star rating cannot exceed Max star rating.", "err");
      return;
    }

    const btn = document.getElementById("btn-corridor-search");
    btn.disabled = true;
    btn.textContent = "Computing Corridor...";
    const grid = document.getElementById("corridor-hotel-grid");
    grid.innerHTML = Array.from({ length: 3 })
      .map(() => `<div class="skeleton-card" aria-hidden="true"></div>`)
      .join("");

    const res = await api.corridorSearch({
      origin,
      destination,
      buffer_km,
      min_stars,
      max_stars,
      guests,
      checkin,
      checkout,
    });

    btn.disabled = false;
    btn.textContent = "Search Corridor Hotels";

    if (!res.ok) {
      const detail = res.data?.detail || "Corridor search failed.";
      onToast(typeof detail === "string" ? detail : "Invalid corridor parameters.", "err");
      grid.innerHTML = `<div class="card panel" style="grid-column:1/-1;"><h3>Corridor Search Error</h3><p class="muted">${esc(typeof detail === "string" ? detail : JSON.stringify(detail))}</p></div>`;
      return;
    }

    state.lastData = res.data;
    state.hasLoadedOnce = true;
    state.selectedJunctions = new Set((res.data.junctions || []).map((j) => j.junction));

    renderRoutingSummary(res.data);
    renderJunctionCheckboxes(res.data);
    renderMapLayers(true);
    renderHotelGrid();
  }

  function init() {
    if (state.initialized) return;
    state.initialized = true;

    populateCityDatalist();

    const slider = document.getElementById("corridor-buffer");
    const sliderVal = document.getElementById("corridor-buffer-val");
    slider.addEventListener("input", () => {
      sliderVal.textContent = `${slider.value} km`;
    });

    document.getElementById("btn-corridor-swap").addEventListener("click", () => {
      const o = document.getElementById("corridor-origin");
      const d = document.getElementById("corridor-destination");
      const tmp = o.value;
      o.value = d.value;
      d.value = tmp;
    });

    document.querySelectorAll(".preset-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        document.querySelectorAll(".preset-chip").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        document.getElementById("corridor-origin").value = chip.dataset.origin;
        document.getElementById("corridor-destination").value = chip.dataset.dest;
        if (chip.dataset.buffer) {
          slider.value = chip.dataset.buffer;
          sliderVal.textContent = `${chip.dataset.buffer} km`;
        }
        runSearch();
      });
    });

    document.getElementById("corridor-search-form").addEventListener("submit", (e) => {
      e.preventDefault();
      runSearch();
    });

    document.getElementById("corridor-toggle-buffer").addEventListener("change", (e) => {
      state.showBuffer = e.target.checked;
      renderMapLayers(false);
    });

    document.getElementById("btn-corridor-fit").addEventListener("click", () => {
      if (state.map && state.lastBounds) {
        state.map.fitBounds(state.lastBounds, { padding: [36, 36], maxZoom: 11 });
      }
    });

    document.getElementById("corridor-sort").addEventListener("change", renderHotelGrid);

    document.getElementById("btn-junc-all").addEventListener("click", () => {
      if (!state.lastData) return;
      state.selectedJunctions = new Set((state.lastData.junctions || []).map((j) => j.junction));
      renderJunctionCheckboxes(state.lastData);
      renderMapLayers(false);
      renderHotelGrid();
    });

    document.getElementById("btn-junc-mid").addEventListener("click", () => {
      if (!state.lastData) return;
      const js = state.lastData.junctions || [];
      if (js.length > 2) {
        state.selectedJunctions = new Set(js.slice(1, -1).map((j) => j.junction));
      } else {
        state.selectedJunctions = new Set(js.map((j) => j.junction));
      }
      renderJunctionCheckboxes(state.lastData);
      renderMapLayers(false);
      renderHotelGrid();
    });
  }

  function onShow() {
    ensureMap();
    if (!state.hasLoadedOnce) {
      runSearch();
    } else if (state.map) {
      setTimeout(() => {
        state.map.invalidateSize();
        if (state.lastBounds) {
          state.map.fitBounds(state.lastBounds, { padding: [36, 36], maxZoom: 11 });
        }
      }, 90);
    }
  }

  return { init, onShow, resizeMap, refreshTileTheme };
}
