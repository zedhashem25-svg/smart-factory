/**
 * Unified Backend API & WebSocket client for Smart Factory (Phase 3A).
 *
 * Security:
 * - Zero hardcoded API keys or credentials.
 * - Uses HttpOnly SameSite=Lax session cookies (`credentials: 'include'`).
 * - Sends `X-Requested-With: SmartFactory` CSRF header on all requests.
 */

const API_BASE = import.meta.env.VITE_API_URL || '';

export function getWsUrl() {
  if (import.meta.env.VITE_WS_URL) return import.meta.env.VITE_WS_URL;
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${window.location.host}/ws`;
}

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function requestJson(path, { method = 'GET', body } = {}) {
  const headers = {
    'X-Requested-With': 'SmartFactory',
  };
  if (body !== undefined) headers['Content-Type'] = 'application/json';

  const res = await fetch(`${API_BASE}${path}`, {
    method,
    headers,
    credentials: 'include',
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });

  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      if (err?.detail) detail = String(err.detail);
    } catch {
      // ignore non-JSON error body
    }
    throw new ApiError(detail, res.status);
  }
  return res.json();
}

export const api = {
  // Authentication & Identity
  getAuthStatus: () => requestJson('/api/v1/auth/status'),

  bootstrapAdmin: (payload) =>
    requestJson('/api/v1/auth/bootstrap', { method: 'POST', body: payload }),

  login: (payload) =>
    requestJson('/api/v1/auth/login', { method: 'POST', body: payload }),

  logout: () =>
    requestJson('/api/v1/auth/logout', { method: 'POST' }),

  getMe: () => requestJson('/api/v1/auth/me'),

  changePassword: (payload) =>
    requestJson('/api/v1/auth/change-password', { method: 'POST', body: payload }),

  // User Management (system_admin)
  listUsers: () => requestJson('/api/v1/users'),

  createUser: (payload) =>
    requestJson('/api/v1/users', { method: 'POST', body: payload }),

  updateUser: (userId, payload) =>
    requestJson(`/api/v1/users/${userId}`, { method: 'PATCH', body: payload }),

  // Operational Endpoints
  getEnterpriseSuite: () => requestJson('/api/v1/enterprise/suite'),

  acknowledgeAlert: (alertId) =>
    requestJson(`/api/v1/alerts/${encodeURIComponent(alertId)}/ack`, { method: 'POST' }),

  annotateDowntime: (payload) =>
    requestJson('/api/v1/downtime/annotate', { method: 'POST', body: payload }),

  updateWorkOrder: (machineId, payload) =>
    requestJson(`/api/v1/work-orders/${encodeURIComponent(machineId)}`, {
      method: 'PUT',
      body: payload,
    }),

  createCmmsOrder: (payload) =>
    requestJson('/api/v1/cmms/work-orders', { method: 'POST', body: payload }),

  updateCmmsStatus: (orderId, status) =>
    requestJson(`/api/v1/cmms/work-orders/${orderId}/status`, {
      method: 'PUT',
      body: { status },
    }),

  sendControlCommand: (payload) =>
    requestJson('/api/v1/control/command', { method: 'POST', body: payload }),

  registerErpConnector: (payload) =>
    requestJson('/api/v1/integrations/erp', { method: 'POST', body: payload }),

  triggerErpSync: (connId) =>
    requestJson(`/api/v1/integrations/erp/${encodeURIComponent(connId)}/sync`, {
      method: 'POST',
    }),

  calculateRoi: (inputs) =>
    requestJson('/api/v1/roi/calculate', { method: 'POST', body: inputs }),

  askAiAssistant: (question) =>
    requestJson('/api/v1/ai/ask', { method: 'POST', body: { question } }),

  getShiftCsvUrl: () => `${API_BASE}/api/v1/reports/shift.csv`,
};
