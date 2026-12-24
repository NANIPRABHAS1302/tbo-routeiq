/**
 * RouteIQ Travel Assistant & Nearby Recommendations Controller (Milestone 3.5E).
 * - On-device Haversine straight-line distance (never mislabeled as road distance)
 * - Explicit permission geolocation with GPS accuracy filter & hysteresis
 * - Single alert per distance threshold (50, 25, 10, 5, 1 km) per journey
 * - Clearly labeled Simulated Journey Mode for indoor demonstrations
 * - Stops cleanly on Stop, Logout, Arrival, or Permission Revoked
 * - Nearby Recommendations strictly from SQLite hotels & OpenStreetMap Overpass
 */

import { api } from "./api-client.js";

const THRESHOLDS_KM = [50, 25, 10, 5, 1];
const HYSTERESIS_KM = 0.3;
const MAX_ACCURACY_M = 1500;

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function haversineStraightLineKm(lat1, lon1, lat2, lon2) {
  const R = 6371.0088;
  const toRad = (deg) => (deg * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(a)));
}

export function createTravelAssistantController({ onToast, onNotificationCreated }) {
  const state = {
    active: false,
    simulated: false,
    watchId: null,
    simTimer: null,
    journeyId: "",
    destination: { name: "Bengaluru", lat: 12.9716, lon: 77.5946, bookingRef: null, checkIn: null, checkOut: null },
    triggeredThresholds: new Set(),
    lastDistanceKm: null,
    currentLat: null,
    currentLon: null,
    destinationsData: null,
    nearbyCategory: "hotels",
  };

  function stopMonitoring(reason = "Travel assistance stopped.") {
    if (state.watchId !== null && navigator.geolocation) {
      navigator.geolocation.clearWatch(state.watchId);
      state.watchId = null;
    }
    if (state.simTimer !== null) {
      clearInterval(state.simTimer);
      state.simTimer = null;
    }
    const wasActive = state.active;
    state.active = false;
    state.simulated = false;
    updateStatusUI(reason);
    if (wasActive && reason) onToast(reason, "ok");
  }

  function updateStatusUI(statusMsg = "") {
    const statusBadge = document.getElementById("ta-status-badge");
    const distEl = document.getElementById("ta-distance-value");
    const modeNote = document.getElementById("ta-mode-note");
    const btnStart = document.getElementById("btn-ta-start");
    const btnSim = document.getElementById("btn-ta-sim");
    const btnStop = document.getElementById("btn-ta-stop");
    if (!statusBadge) return;

    if (state.active) {
      statusBadge.textContent = state.simulated ? "SIMULATED JOURNEY (DEMO)" : "LIVE GPS ACTIVE";
      statusBadge.className = state.simulated ? "badge badge-warning" : "badge badge-success";
      if (btnStart) btnStart.disabled = true;
      if (btnSim) btnSim.disabled = true;
      if (btnStop) btnStop.disabled = false;
    } else {
      statusBadge.textContent = "IDLE";
      statusBadge.className = "badge badge-neutral";
      if (btnStart) btnStart.disabled = false;
      if (btnSim) btnSim.disabled = false;
      if (btnStop) btnStop.disabled = true;
    }

    if (distEl) {
      distEl.textContent =
        state.lastDistanceKm !== null ? `${state.lastDistanceKm.toFixed(1)} km` : "—";
    }
    if (modeNote && statusMsg) {
      modeNote.textContent = statusMsg;
    }

    const thHost = document.getElementById("ta-thresholds-strip");
    if (thHost) {
      thHost.innerHTML = THRESHOLDS_KM.map((t) => {
        const hit = state.triggeredThresholds.has(t);
        return `<span class="badge ${hit ? "badge-success" : "badge-neutral"}">${t} km ${hit ? "✓" : ""}</span>`;
      }).join("");
    }
  }

  async function processPosition(lat, lon, accuracyM = 20, isSimulated = false) {
    if (!state.active) return;
    if (!isSimulated && accuracyM > MAX_ACCURACY_M) {
      updateStatusUI(`GPS accuracy low (±${Math.round(accuracyM)}m) — waiting for clearer signal.`);
      return;
    }

    state.currentLat = lat;
    state.currentLon = lon;
    const distKm = haversineStraightLineKm(lat, lon, state.destination.lat, state.destination.lon);
    state.lastDistanceKm = distKm;

    for (const th of THRESHOLDS_KM) {
      if (!state.triggeredThresholds.has(th) && distKm <= th - (isSimulated ? 0 : Math.min(HYSTERESIS_KM, th * 0.05))) {
        state.triggeredThresholds.add(th);
        const prefix = isSimulated ? "[Simulated Journey] " : "";
        onToast(`${prefix}Within ${th} km straight-line of ${state.destination.name}!`, "ok");
        await api.recordTravelAlert({
          journey_id: state.journeyId,
          destination_name: state.destination.name,
          threshold_km: th,
          straight_line_km: Number(distKm.toFixed(2)),
          simulated: isSimulated,
        }).catch(() => {});
        if (onNotificationCreated) onNotificationCreated();
      }
    }

    const modeDesc = isSimulated
      ? `Simulated demo progress toward ${state.destination.name} (NOT real GPS). Straight-line Haversine distance.`
      : `On-device GPS active (±${Math.round(accuracyM)}m). Straight-line Haversine distance — not road distance.`;
    updateStatusUI(modeDesc);

    if (distKm <= 0.8) {
      stopMonitoring(`Arrived near ${state.destination.name}. Travel assistance automatically stopped.`);
    }
  }

  function startLiveGps() {
    if (!navigator.geolocation) {
      onToast("Browser geolocation is unavailable on this device. Use Simulated Journey Mode for demo.", "warn");
      updateStatusUI("Geolocation API unavailable in this browser.");
      return;
    }
    state.active = true;
    state.simulated = false;
    state.triggeredThresholds = new Set();
    state.journeyId = `live-${Date.now()}`;
    updateStatusUI("Requesting browser geolocation permission...");

    state.watchId = navigator.geolocation.watchPosition(
      (pos) => {
        processPosition(pos.coords.latitude, pos.coords.longitude, pos.coords.accuracy || 25, false);
      },
      (err) => {
        const msg =
          err.code === 1
            ? "Location permission denied. Live GPS monitoring stopped."
            : "Unable to acquire GPS fix. Monitoring stopped.";
        stopMonitoring(msg);
      },
      { enableHighAccuracy: true, maximumAge: 10000, timeout: 15000 }
    );
  }

  function startSimulatedJourney() {
    stopMonitoring("");
    state.active = true;
    state.simulated = true;
    state.triggeredThresholds = new Set();
    state.journeyId = `sim-${Date.now()}`;

    // Synthetic approach coordinates moving along latitude toward destination (62 km -> 0.5 km)
    const offsetsDeg = [0.56, 0.42, 0.21, 0.085, 0.04, 0.006];
    let stepIdx = 0;

    const tick = () => {
      if (!state.active || stepIdx >= offsetsDeg.length) {
        if (state.simTimer) clearInterval(state.simTimer);
        return;
      }
      const off = offsetsDeg[stepIdx];
      stepIdx += 1;
      processPosition(state.destination.lat - off, state.destination.lon, 10, true);
    };

    tick();
    state.simTimer = setInterval(tick, 900);
  }

  async function loadNearby(category = state.nearbyCategory) {
    state.nearbyCategory = category;
    const host = document.getElementById("ta-nearby-list");
    const attr = document.getElementById("ta-nearby-attribution");
    if (!host) return;
    host.innerHTML = `<div class="skeleton-card" aria-hidden="true"></div>`;

    const lat = state.currentLat ?? state.destination.lat;
    const lon = state.currentLon ?? state.destination.lon;
    const res = await api.getNearbyRecommendations({ lat, lon, category, radius_km: 15 });
    if (!res.ok) {
      host.innerHTML = `<p class="muted">Unable to fetch nearby locations right now.</p>`;
      return;
    }

    if (attr) attr.textContent = `Source: ${res.data.attribution || "Verified provider"} · Straight-line Haversine distance`;
    const items = res.data.items || [];
    if (res.data.status === "unavailable") {
      host.innerHTML = `<div class="elevated-box"><p class="muted" style="margin:0;">${esc(res.data.message || "Nearby location service is offline/unavailable.")}</p></div>`;
      return;
    }
    if (!items.length) {
      host.innerHTML = `<div class="elevated-box"><p class="muted" style="margin:0;">No verified ${esc(category.replace("_", " "))} records found within 15 km.</p></div>`;
      return;
    }

    host.innerHTML = items
      .map(
        (it) => `
      <div class="elevated-box ta-nearby-card">
        <div class="review-head">
          <strong>${esc(it.name)}</strong>
          <span class="badge badge-info">${it.straight_line_km} km straight-line</span>
        </div>
        <p class="muted" style="margin:0.25rem 0 0;font-size:0.75rem;">
          ${it.star_rating ? `${it.star_rating}★ · ` : ""}${esc(it.address || it.cuisine || it.operator || it.source || "")}
        </p>
      </div>`
      )
      .join("");
  }

  async function refresh() {
    const res = await api.getTravelDestinations();
    const sel = document.getElementById("ta-dest-select");
    const bkInfo = document.getElementById("ta-booking-card");
    if (!sel) return;

    const bks = res.ok ? res.data.booking_destinations || [] : [];
    const presets = res.ok ? res.data.preset_destinations || [] : [];
    state.destinationsData = { bks, presets };

    const opts = [
      ...bks.map(
        (b) =>
          `<option value="bk:${b.booking_id}">${esc(b.hotel_name)} (${esc(b.city_name)}) — Booking ${esc(b.booking_ref)}</option>`
      ),
      ...presets.map(
        (p) => `<option value="pr:${esc(p.label)}">${esc(p.label)} (Route Hub)</option>`
      ),
    ];
    sel.innerHTML = opts.join("");

    if (bks.length > 0) {
      const b = bks[0];
      state.destination = {
        name: `${b.hotel_name}, ${b.city_name}`,
        lat: b.lat,
        lon: b.lon,
        bookingRef: b.booking_ref,
        checkIn: b.check_in,
        checkOut: b.check_out,
      };
      if (bkInfo) {
        bkInfo.innerHTML = `<strong>Confirmed Stay:</strong> ${esc(b.hotel_name)} (<code>${esc(b.booking_ref)}</code>) · Check-in: ${esc(b.check_in)} · Check-out: ${esc(b.check_out)}`;
      }
    } else if (presets.length > 0) {
      const p = presets[0];
      state.destination = { name: p.label, lat: p.lat, lon: p.lon, bookingRef: null, checkIn: null, checkOut: null };
      if (bkInfo) {
        bkInfo.innerHTML = `<span class="muted">No upcoming confirmed booking yet — select any destination hub or enter manual coordinates below.</span>`;
      }
    }
    updateStatusUI("Ready. Click Start Travel Assistance for live GPS or Simulated Journey Mode for demo.");
    loadNearby("hotels");
  }

  function init() {
    document.getElementById("ta-dest-select")?.addEventListener("change", (e) => {
      const val = e.target.value;
      if (!state.destinationsData) return;
      if (val.startsWith("bk:")) {
        const id = Number(val.slice(3));
        const b = state.destinationsData.bks.find((x) => x.booking_id === id);
        if (b) {
          state.destination = {
            name: `${b.hotel_name}, ${b.city_name}`,
            lat: b.lat,
            lon: b.lon,
            bookingRef: b.booking_ref,
            checkIn: b.check_in,
            checkOut: b.check_out,
          };
        }
      } else if (val.startsWith("pr:")) {
        const lbl = val.slice(3);
        const p = state.destinationsData.presets.find((x) => x.label === lbl);
        if (p) {
          state.destination = { name: p.label, lat: p.lat, lon: p.lon, bookingRef: null, checkIn: null, checkOut: null };
        }
      }
      state.currentLat = null;
      state.currentLon = null;
      loadNearby(state.nearbyCategory);
    });

    document.getElementById("btn-ta-manual-apply")?.addEventListener("click", () => {
      const name = document.getElementById("ta-manual-name")?.value.trim() || "Custom Destination";
      const lat = Number(document.getElementById("ta-manual-lat")?.value);
      const lon = Number(document.getElementById("ta-manual-lon")?.value);
      if (!Number.isFinite(lat) || !Number.isFinite(lon) || lat < -90 || lat > 90 || lon < -180 || lon > 180) {
        onToast("Enter valid latitude (-90..90) and longitude (-180..180).", "err");
        return;
      }
      state.destination = { name, lat, lon, bookingRef: null, checkIn: null, checkOut: null };
      onToast(`Destination set to ${name}`, "ok");
      loadNearby(state.nearbyCategory);
    });

    document.getElementById("btn-ta-start")?.addEventListener("click", startLiveGps);
    document.getElementById("btn-ta-sim")?.addEventListener("click", startSimulatedJourney);
    document.getElementById("btn-ta-stop")?.addEventListener("click", () => stopMonitoring("Travel assistance stopped by user."));

    document.querySelectorAll(".ta-cat-btn").forEach((b) => {
      b.addEventListener("click", () => {
        document.querySelectorAll(".ta-cat-btn").forEach((x) => x.classList.remove("active"));
        b.classList.add("active");
        loadNearby(b.dataset.cat);
      });
    });
  }

  return { init, refresh, stopMonitoring };
}
