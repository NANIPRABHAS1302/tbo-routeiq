/**
 * Typed Fetch client for TBO RouteIQ backend API.
 * Uses scoped role headers only (zero raw API keys or secrets in frontend).
 */

let currentRole = "b2c";

export function setClientRole(role) {
  currentRole = role;
}

export function getClientRole() {
  return currentRole;
}

async function request(url, { method = "GET", body = null, roleOverride = null } = {}) {
  const headers = {
    "X-RouteIQ-Role": roleOverride || currentRole,
  };
  if (body !== null) {
    headers["Content-Type"] = "application/json";
  }

  const resp = await fetch(url, {
    method,
    headers,
    body: body !== null ? JSON.stringify(body) : undefined,
  });

  let data = null;
  try {
    data = await resp.json();
  } catch {
    data = { detail: resp.statusText };
  }

  return { ok: resp.ok, status: resp.status, data };
}

export const api = {
  getHotels: (city = null) =>
    request(city ? `/api/hotels?city=${encodeURIComponent(city)}` : "/api/hotels"),

  searchHotels: (payload) =>
    request("/api/search", { method: "POST", body: payload }),

  corridorSearch: (payload) =>
    request("/api/corridor-search", { method: "POST", body: payload, roleOverride: "b2c" }),

  bookOffer: (payload) =>
    request("/api/book", { method: "POST", body: payload }),

  getMetrics: () =>
    request("/api/metrics"),

  getOpsSuppliers: () =>
    request("/api/ops/suppliers", { roleOverride: "admin" }),

  getOpsEvents: (correlationId = null) =>
    request(
      correlationId
        ? `/api/ops/events?correlation_id=${encodeURIComponent(correlationId)}`
        : "/api/ops/events",
      { roleOverride: "admin" }
    ),

  simulateFault: (payload) =>
    request("/api/ops/simulate-fault", { method: "POST", body: payload, roleOverride: "admin" }),

  getAdminConfig: () =>
    request("/api/admin/config", { roleOverride: "admin" }),

  updateAdminConfig: (payload) =>
    request("/api/admin/config", { method: "POST", body: payload, roleOverride: "admin" }),
};
