/**
 * Unified Backend API & WebSocket client for Smart Factory.
 *
 * NOTE (Phase 2 Audit Transparency):
 * The current backend (v2.0.0) uses static lab X-API-Key headers rather than
 * JWT user sessions. Those headers are centralized here (instead of scattered
 * across UI components) and will be replaced by session/JWT auth in Phase 3.
 */

const API_BASE = import.meta.env.VITE_API_URL || '';

export function getWsUrl() {
  if (import.meta.env.VITE_WS_URL) return import.meta.env.VITE_WS_URL;
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${window.location.host}/ws`;
}

// Centralized lab-mode role keys (to be replaced by JWT auth in Phase 3)
const LAB_ROLE_KEYS = {
  operator: 'sf-operator-lab-key',
  maintenance: 'sf-maint-lab-key',
  engineer: 'sf-eng-lab-key',
};

async function requestJson(path, { method = 'GET', body, role } = {}) {
  const headers = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (role && LAB_ROLE_KEYS[role]) headers['X-API-Key'] = LAB_ROLE_KEYS[role];

  const res = await fetch(`${API_BASE}${path}`, {
    method,
    headers,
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
    throw new Error(detail);
  }
  return res.json();
}

export const api = {
  getEnterpriseSuite: () => requestJson('/api/v1/enterprise/suite'),

  acknowledgeAlert: (alertId) =>
    requestJson(`/api/v1/alerts/${encodeURIComponent(alertId)}/ack`, { method: 'POST' }),

  annotateDowntime: (payload) =>
    requestJson('/api/v1/downtime/annotate', {
      method: 'POST',
      role: 'operator',
      body: payload,
    }),

  updateWorkOrder: (machineId, payload) =>
    requestJson(`/api/v1/work-orders/${encodeURIComponent(machineId)}`, {
      method: 'PUT',
      role: 'engineer',
      body: payload,
    }),

  createCmmsOrder: (payload) =>
    requestJson('/api/v1/cmms/work-orders', {
      method: 'POST',
      role: 'maintenance',
      body: payload,
    }),

  updateCmmsStatus: (orderId, status) =>
    requestJson(`/api/v1/cmms/work-orders/${orderId}/status`, {
      method: 'PUT',
      role: 'maintenance',
      body: { status },
    }),

  sendControlCommand: (payload) =>
    requestJson('/api/v1/control/command', {
      method: 'POST',
      role: 'engineer',
      body: payload,
    }),

  registerErpConnector: (payload) =>
    requestJson('/api/v1/integrations/erp', {
      method: 'POST',
      role: 'engineer',
      body: payload,
    }),

  triggerErpSync: (connId) =>
    requestJson(`/api/v1/integrations/erp/${encodeURIComponent(connId)}/sync`, {
      method: 'POST',
      role: 'engineer',
    }),

  calculateRoi: (inputs) =>
    requestJson('/api/v1/roi/calculate', {
      method: 'POST',
      body: inputs,
    }),

  askAiAssistant: (question) =>
    requestJson('/api/v1/ai/ask', {
      method: 'POST',
      body: { question },
    }),

  getShiftCsvUrl: () => `${API_BASE}/api/v1/reports/shift.csv`,
};
