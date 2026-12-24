/**
 * Typed Fetch client for TBO RouteIQ backend API.
 * Supports HttpOnly server-managed cookie sessions + CSRF protection (`X-CSRF-Token`)
 * alongside backward-compatible scoped role headers (zero raw API keys in frontend).
 */

let currentRole = "b2c";
let csrfToken = "";

export function setClientRole(role) {
  currentRole = role;
}

export function getClientRole() {
  return currentRole;
}

export function setCsrfToken(token) {
  csrfToken = token || "";
}

function readCookie(name) {
  const match = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : "";
}

function getEffectiveCsrf() {
  return csrfToken || readCookie("riq_csrf") || "";
}

async function request(url, { method = "GET", body = null, roleOverride = null, signal = undefined } = {}) {
  const headers = {
    "X-RouteIQ-Role": roleOverride || currentRole,
  };
  if (body !== null) {
    headers["Content-Type"] = "application/json";
  }
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method.toUpperCase())) {
    const token = getEffectiveCsrf();
    if (token) {
      headers["X-CSRF-Token"] = token;
    }
  }

  const resp = await fetch(url, {
    method,
    headers,
    credentials: "same-origin",
    signal,
    body: body !== null ? JSON.stringify(body) : undefined,
  });

  let data = null;
  try {
    data = await resp.json();
  } catch {
    data = { detail: resp.statusText };
  }

  if (data && typeof data.csrf_token === "string") {
    csrfToken = data.csrf_token;
  }

  return { ok: resp.ok, status: resp.status, data };
}

export const api = {
  // Core search, corridor, checkout, metrics & ops
  getHotels: (city = null) =>
    request(city ? `/api/hotels?city=${encodeURIComponent(city)}` : "/api/hotels"),
  getHotelDetail: (hotelCode, params = {}) => {
    const qs = new URLSearchParams(params).toString();
    return request(`/api/hotels/${encodeURIComponent(hotelCode)}/detail${qs ? `?${qs}` : ""}`);
  },
  searchHotels: (payload) => request("/api/search", { method: "POST", body: payload }),
  corridorSearch: (payload) =>
    request("/api/corridor-search", { method: "POST", body: payload, roleOverride: "b2c" }),
  bookOffer: (payload) => request("/api/book", { method: "POST", body: payload }),
  getMetrics: () => request("/api/metrics"),
  getOpsSuppliers: () => request("/api/ops/suppliers", { roleOverride: "admin" }),
  getOpsEvents: (correlationId = null) =>
    request(
      correlationId
        ? `/api/ops/events?correlation_id=${encodeURIComponent(correlationId)}`
        : "/api/ops/events",
      { roleOverride: "admin" }
    ),
  simulateFault: (payload) =>
    request("/api/ops/simulate-fault", { method: "POST", body: payload, roleOverride: "admin" }),
  getAdminConfig: () => request("/api/admin/config", { roleOverride: "admin" }),
  updateAdminConfig: (payload) =>
    request("/api/admin/config", { method: "POST", body: payload, roleOverride: "admin" }),
  getTboSettings: () => request("/api/tbo-settings"),
  updateTboSettings: (payload) =>
    request("/api/tbo-settings", { method: "POST", body: payload }),
  testTboConnection: (sampleHotelCode = "1345320") =>
    request("/api/tbo-test", {
      method: "POST",
      body: { sample_hotel_code: sampleHotelCode },
    }),

  // Authentication & Session
  authMe: () => request("/api/auth/me"),
  authProviders: () => request("/api/auth/providers"),
  authLogin: (payload) => request("/api/auth/login", { method: "POST", body: payload }),
  authRegister: (payload) => request("/api/auth/register", { method: "POST", body: payload }),
  authLogout: () => request("/api/auth/logout", { method: "POST", body: {} }),
  authUpdateProfile: (payload) => request("/api/auth/profile", { method: "PATCH", body: payload }),
  authNotifications: () => request("/api/notifications"),
  authReadNotification: (id) => request(`/api/notifications/${id}/read`, { method: "POST", body: {} }),
  requestPhoneOtp: (payload) => request("/api/auth/otp/request", { method: "POST", body: payload }),
  verifyPhoneOtp: (payload) => request("/api/auth/otp/verify", { method: "POST", body: payload }),
  googleOidcStart: () => request("/api/auth/google/start"),
  passkeyRegisterOptions: () => request("/api/auth/passkey/register/options", { method: "POST", body: {} }),
  passkeyRegisterVerify: (payload) => request("/api/auth/passkey/register/verify", { method: "POST", body: payload }),
  passkeyLoginOptions: (email) => request("/api/auth/passkey/login/options", { method: "POST", body: { email } }),
  passkeyLoginVerify: (payload) => request("/api/auth/passkey/login/verify", { method: "POST", body: payload }),

  // Notification Centre
  getNotifications: () => request("/api/notifications"),
  markNotificationRead: (id) => request(`/api/notifications/${id}/read`, { method: "POST", body: {} }),
  markAllNotificationsRead: () => request("/api/notifications/read-all", { method: "POST", body: {} }),
  getNotificationPreferences: () => request("/api/notifications/preferences"),
  updateNotificationPreferences: (payload) => request("/api/notifications/preferences", { method: "PUT", body: payload }),

  // Travel Assistant & Nearby Recommendations
  getTravelDestinations: () => request("/api/travel-assistant/destinations"),
  recordTravelAlert: (payload) => request("/api/travel-assistant/alert", { method: "POST", body: payload }),
  getNearbyRecommendations: (params) => {
    const qs = new URLSearchParams(params).toString();
    return request(`/api/travel-assistant/nearby?${qs}`);
  },

  // Dynamic Occupancy Pricing
  calculatePricing: (payload, { signal } = {}) =>
    request("/api/pricing/calculate", { method: "POST", body: payload, signal }),

  // Hotel Owner Portal
  ownerDashboard: (hotelCode = "") =>
    request(`/api/owner/dashboard${hotelCode ? `?hotel_code=${encodeURIComponent(hotelCode)}` : ""}`),
  ownerProperties: () => request("/api/owner/properties"),
  ownerSubmitProperty: (payload) => request("/api/owner/properties", { method: "POST", body: payload }),
  ownerRooms: (hotelCode = "") =>
    request(`/api/owner/rooms${hotelCode ? `?hotel_code=${encodeURIComponent(hotelCode)}` : ""}`),
  ownerCreateRoom: (payload) => request("/api/owner/rooms", { method: "POST", body: payload }),
  ownerUpdateRoom: (roomId, payload) =>
    request(`/api/owner/rooms/${roomId}`, { method: "PATCH", body: payload }),
  ownerDeactivateRoom: (roomId) =>
    request(`/api/owner/rooms/${roomId}/deactivate`, { method: "POST", body: {} }),
  ownerBookings: (hotelCode = "") =>
    request(`/api/owner/bookings${hotelCode ? `?hotel_code=${encodeURIComponent(hotelCode)}` : ""}`),
  ownerAllocate: (payload) => request("/api/owner/allocations", { method: "POST", body: payload }),
  ownerBookingStatus: (bookingId, status) =>
    request(`/api/owner/bookings/${bookingId}/status`, { method: "PATCH", body: { status } }),
  ownerCalendar: (hotelCode = "", startDate = "") => {
    const qs = new URLSearchParams();
    if (hotelCode) qs.set("hotel_code", hotelCode);
    if (startDate) qs.set("start_date", startDate);
    const s = qs.toString();
    return request(`/api/owner/calendar${s ? `?${s}` : ""}`);
  },
  ownerMaintenance: (hotelCode = "") =>
    request(`/api/owner/maintenance${hotelCode ? `?hotel_code=${encodeURIComponent(hotelCode)}` : ""}`),
  ownerCreateMaintenance: (payload) => request("/api/owner/maintenance", { method: "POST", body: payload }),
  ownerUpdateMaintenance: (reqId, payload) =>
    request(`/api/owner/maintenance/${reqId}`, { method: "PATCH", body: payload }),
  ownerHousekeeping: (hotelCode = "") =>
    request(`/api/owner/housekeeping${hotelCode ? `?hotel_code=${encodeURIComponent(hotelCode)}` : ""}`),
  ownerUpdateHousekeeping: (taskId, payload) =>
    request(`/api/owner/housekeeping/${taskId}`, { method: "PATCH", body: payload }),
  ownerDining: (hotelCode = "") =>
    request(`/api/owner/dining${hotelCode ? `?hotel_code=${encodeURIComponent(hotelCode)}` : ""}`),
  ownerUpsertMealPlan: (payload) => request("/api/owner/dining/meal-plans", { method: "PUT", body: payload }),
  ownerUpsertDietary: (payload) => request("/api/owner/dining/dietary", { method: "PUT", body: payload }),
  ownerPricing: (hotelCode = "") =>
    request(`/api/owner/pricing${hotelCode ? `?hotel_code=${encodeURIComponent(hotelCode)}` : ""}`),
  ownerPricingRules: (hotelCode = "") =>
    request(`/api/owner/pricing-rules${hotelCode ? `?hotel_code=${encodeURIComponent(hotelCode)}` : ""}`),
  ownerUpdatePricingRule: (payload) =>
    request("/api/owner/pricing-rules", { method: "PUT", body: payload }),
  ownerCreateRatePlan: (payload) => request("/api/owner/pricing/rate-plans", { method: "POST", body: payload }),
  ownerReviews: (hotelCode = "") =>
    request(`/api/owner/reviews${hotelCode ? `?hotel_code=${encodeURIComponent(hotelCode)}` : ""}`),
  ownerRespondReview: (reviewId, response_text) =>
    request(`/api/owner/reviews/${reviewId}/respond`, { method: "POST", body: { response_text } }),
  ownerReports: (hotelCode = "") =>
    request(`/api/owner/reports${hotelCode ? `?hotel_code=${encodeURIComponent(hotelCode)}` : ""}`),

  // Guest Portal
  guestQuote: (payload) => request("/api/guest/bookings/quote", { method: "POST", body: payload }),
  guestCreateBooking: (payload) => request("/api/guest/bookings", { method: "POST", body: payload }),
  guestBookings: () => request("/api/guest/bookings"),
  guestReceipt: (bookingRef) => request(`/api/guest/bookings/${encodeURIComponent(bookingRef)}/receipt`),
  guestSaved: () => request("/api/guest/saved"),
  guestSaveHotel: (hotelCode) => request(`/api/guest/saved/${encodeURIComponent(hotelCode)}`, { method: "POST", body: {} }),
  guestRemoveSaved: (hotelCode) => request(`/api/guest/saved/${encodeURIComponent(hotelCode)}`, { method: "DELETE" }),
  guestReviews: () => request("/api/guest/reviews"),
  guestSubmitReview: (payload) => request("/api/guest/reviews", { method: "POST", body: payload }),

  // Admin Governance
  adminUsers: () => request("/api/admin/users"),
  adminProvisionUser: (payload) => request("/api/admin/users", { method: "POST", body: payload }),
  adminUserStatus: (userId, account_status) =>
    request(`/api/admin/users/${userId}/status`, { method: "PATCH", body: { account_status } }),
  adminProperties: () => request("/api/admin/properties"),
  adminApproveProperty: (hotelCode, approval_status) =>
    request(`/api/admin/properties/${encodeURIComponent(hotelCode)}/approval`, {
      method: "PATCH",
      body: { approval_status },
    }),
  adminAssignOwner: (payload) => request("/api/admin/owner-assignments", { method: "POST", body: payload }),
  adminBookings: () => request("/api/admin/bookings"),
  adminMaintenance: () => request("/api/admin/maintenance"),
  adminReviews: () => request("/api/admin/reviews"),
  adminModerateReview: (reviewId, moderation_status) =>
    request(`/api/admin/reviews/${reviewId}/moderate`, {
      method: "PATCH",
      body: { moderation_status },
    }),
  adminAuditLogs: () => request("/api/admin/audit-logs"),

  // Phase 3.6 — Sightseeing, Same-Product Comparison, Inspectors & Evaluation
  searchSightseeing: (params = {}) => {
    const qs = new URLSearchParams(params).toString();
    return request(`/api/sightseeing/search${qs ? `?${qs}` : ""}`);
  },
  sightseeingDetail: (attractionId, params = {}) => {
    const qs = new URLSearchParams(params).toString();
    return request(`/api/sightseeing/${encodeURIComponent(attractionId)}/detail${qs ? `?${qs}` : ""}`);
  },
  bookSightseeing: (payload) => request("/api/sightseeing/book", { method: "POST", body: payload }),
  mySightseeingBookings: () => request("/api/sightseeing/bookings"),
  compareSameHotel: (hotelCode, params = {}) => {
    const qs = new URLSearchParams(params).toString();
    return request(`/api/compare/hotel/${encodeURIComponent(hotelCode)}${qs ? `?${qs}` : ""}`);
  },
  adminPropertyMatching: () => request("/api/admin/property-matching"),
  adminReviewPropertyMatch: (payload) =>
    request("/api/admin/property-matching/review", { method: "POST", body: payload }),
  adminRoomMatching: () => request("/api/admin/room-matching"),
  adminSightseeingMatching: () => request("/api/admin/sightseeing-matching"),
  adminContentEnrichment: () => request("/api/admin/content-enrichment"),
  adminImageEnrichment: () => request("/api/admin/image-enrichment"),
  adminRankingInspector: (sortBy = "recommended") =>
    request(`/api/admin/ranking-inspector?sort_by=${encodeURIComponent(sortBy)}`),
  getPhase36Metrics: () => request("/api/metrics/phase3_6"),

  // Phase 3.7 — Official TBO Provider Integration & 3-Mode Source Control
  getIntegrationsStatus: () => request("/api/integrations/status"),
  setIntegrationMode: (mode) =>
    request("/api/integrations/mode", { method: "POST", body: { mode } }),
  testIntegrationHotel: () => request("/api/integrations/test-hotel", { method: "POST", body: {} }),
  tboLiveHotelSearch: (payload) =>
    request("/api/integrations/hotel-search", { method: "POST", body: payload }),
  getExecutiveTboValidation: () => request("/api/integrations/executive-summary"),
};
