const API_BASE = "";

async function request(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, options);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      detail = data.detail || JSON.stringify(data);
    } catch {
      detail = await res.text();
    }
    throw new Error(detail);
  }
  return res.json();
}

export const api = {
  getHealth: () => request("/api/health"),
  getMetrics: () => request("/api/dashboard/metrics"),
  listIncidents: (params = {}) => {
    const qs = new URLSearchParams(
      Object.entries(params).filter(([, v]) => v !== undefined && v !== "")
    ).toString();
    return request(`/api/incidents${qs ? `?${qs}` : ""}`);
  },
  getIncident: (id) => request(`/api/incidents/${id}`),
  ingestIncident: (payload) =>
    request("/api/incidents/ingest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  uploadIncidentFile: (formData) =>
    request("/api/incidents/upload", {
      method: "POST",
      body: formData,
    }),
  decideStep: (incidentId, stepId, payload) =>
    request(`/api/incidents/${incidentId}/recommendations/${stepId}/decision`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  verifyIncident: (incidentId, payload) =>
    request(`/api/incidents/${incidentId}/verify`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  listMemories: (memoryType = "") =>
    request(`/api/memory${memoryType ? `?memory_type=${encodeURIComponent(memoryType)}` : ""}`),
  recallMemories: (query, limit = 5) =>
    request("/api/memory/recall", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query, limit }),
    }),
  getHdfsStatus: () => request("/api/dataset/hdfs/status"),
  preprocessHdfs: (payload) =>
    request("/api/dataset/hdfs/preprocess", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  importHdfsSamples: (count = 4, onlyAnomalies = false) =>
    request("/api/dataset/hdfs/import-samples", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ count, only_anomalies: onlyAnomalies }),
    }),
  listEvaluations: () => request("/api/evaluation/runs"),
  runEvaluation: () => request("/api/evaluation/run", { method: "POST" }),
};
