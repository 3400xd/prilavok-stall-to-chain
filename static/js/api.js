/** Thin REST API client for the Python SQLite backend. */

async function request(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) {
    const err = new Error((data && data.error) || `Ошибка сервера (${res.status})`);
    err.code = data && data.code;
    err.details = data && data.details;
    throw err;
  }
  return data;
}

function buildQuery(params) {
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== null && v !== undefined && v !== "" && v !== "all") {
      qs.set(k, String(v));
    }
  });
  const str = qs.toString();
  return str ? `?${str}` : "";
}

export const api = {
  getState(storeId = null) {
    return request(`/api/state${buildQuery({ store_id: storeId })}`);
  },
  getInventory(filters = {}) {
    return request(`/api/inventory${buildQuery(filters)}`);
  },
  getOperations(filters = {}) {
    return request(`/api/operations${buildQuery(filters)}`);
  },
  reconcile() {
    return request("/api/reconcile");
  },
  supply(payload) {
    return request("/api/supply", { method: "POST", body: JSON.stringify(payload) });
  },
  sale(payload) {
    return request("/api/sale", { method: "POST", body: JSON.stringify(payload) });
  },
  updatePrice(payload) {
    return request("/api/price", { method: "POST", body: JSON.stringify(payload) });
  },
  ownerWithdraw(amount) {
    return request("/api/owner/withdraw", { method: "POST", body: JSON.stringify({ amount }) });
  },
  ownerInvest(amount) {
    return request("/api/owner/invest", { method: "POST", body: JSON.stringify({ amount }) });
  },
  transfer(payload) {
    return request("/api/transfer", { method: "POST", body: JSON.stringify(payload) });
  },
  simulate(days) {
    return request("/api/simulate", { method: "POST", body: JSON.stringify({ days }) });
  },
  tick(storeId = null) {
    return request("/api/tick", { method: "POST", body: JSON.stringify({ store_id: storeId }) });
  },
  advisor(useAi = false) {
    return request("/api/advisor", { method: "POST", body: JSON.stringify({ use_ai: useAi }) });
  },
  operationsCsvUrl(filters = {}) {
    return `/api/operations/export.csv${buildQuery(filters)}`;
  },
  upgradeStage() {
    return request("/api/upgrade", { method: "POST", body: JSON.stringify({}) });
  },
  createRule(payload) {
    return request("/api/automation/rules", { method: "POST", body: JSON.stringify(payload) });
  },
  updateRule(id, payload) {
    return request(`/api/automation/rules/${id}`, { method: "PATCH", body: JSON.stringify(payload) });
  },
  deleteRule(id) {
    return request(`/api/automation/rules/${id}`, { method: "DELETE" });
  },
  runAutomation() {
    return request("/api/automation/run", { method: "POST", body: JSON.stringify({}) });
  },
  resetAdaptation() {
    return request("/api/adaptation/reset", { method: "POST", body: JSON.stringify({}) });
  },
  resetGame() {
    return request("/api/game/reset", { method: "POST", body: JSON.stringify({}) });
  },
};
