import React, { useEffect, useMemo, useState } from "react";
import { ArrowUpRight, Database, Search } from "lucide-react";
import { api } from "../api";
import { SourceBadge } from "./Badges";

const MEMORY_SECTIONS = [
  { id: "all", label: "All Records" },
  { id: "verified_resolution", label: "Verified Resolutions" },
  { id: "failed_attempt", label: "Failed Attempts" },
  { id: "incident_summary", label: "Incident Summaries" },
  { id: "knowledge_base", label: "Knowledge Base" },
];

export default function MemoryView({ onOpenIncident }) {
  const [data, setData] = useState(null);
  const [activeType, setActiveType] = useState("all");
  const [filterText, setFilterText] = useState("");
  const [recallQuery, setRecallQuery] = useState("");
  const [recallResult, setRecallResult] = useState(null);
  const [searching, setSearching] = useState(false);

  useEffect(() => {
    api.listMemories("").then(setData);
  }, []);

  const records = data?.records || [];

  const counts = useMemo(() => {
    const c = { all: records.length, verified_resolution: 0, failed_attempt: 0, incident_summary: 0, knowledge_base: 0 };
    records.forEach((r) => {
      if (c[r.memory_type] !== undefined) c[r.memory_type] += 1;
    });
    return c;
  }, [records]);

  const filteredRecords = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    return records.filter((r) => {
      if (activeType !== "all" && r.memory_type !== activeType) return false;
      if (!q) return true;
      return (
        (r.title || "").toLowerCase().includes(q) ||
        (r.content || "").toLowerCase().includes(q) ||
        (r.incident_id || "").toLowerCase().includes(q) ||
        (r.provenance || "").toLowerCase().includes(q)
      );
    });
  }, [records, activeType, filterText]);

  const handleRecall = async (e) => {
    e.preventDefault();
    if (!recallQuery.trim()) return;
    setSearching(true);
    try {
      const res = await api.recallMemories(recallQuery, 6);
      setRecallResult(res);
    } finally {
      setSearching(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <div className="eyebrow">Long-Term Learning</div>
          <h1 className="page-title">
            Memory <em>Explorer</em>
          </h1>
          <p className="page-subtitle">
            Inspect verified resolutions, failed attempts, and incident summaries that guide recurring investigations.
          </p>
        </div>
      </div>

      <div className="form-grid-2">
        <div className="banner banner-plum" style={{ marginBottom: 18 }}>
          <strong>How Memory Influences Investigations:</strong> Verified resolutions boost matching root-cause hypotheses and proven steps, while failed attempts are explicitly injected to prevent repeating unsuccessful actions without justification.
        </div>
        {data && (
          <div className={`banner ${data.hindsight?.connected ? "banner-sage" : "banner-amber"}`} style={{ marginBottom: 18 }}>
            <strong>Hindsight Synchronization:</strong>{" "}
            {data.hindsight?.connected
              ? `Connected to ${data.hindsight.base_url} (Bank: ${data.hindsight.bank_id}, v${data.hindsight.version})`
              : `Local Embedding Fallback Active (${data.hindsight?.error || "External Hindsight server offline"})`}
          </div>
        )}
      </div>

      {/* Semantic / Hindsight Recall Tester */}
      <form className="surface-card" onSubmit={handleRecall}>
        <div className="surface-card-header">
          <div>
            <div className="eyebrow">Similarity Search</div>
            <h2 className="section-heading">Query Historical Memory</h2>
          </div>
        </div>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
          <input
            className="input"
            style={{ flex: "1 1 300px" }}
            value={recallQuery}
            onChange={(e) => setRecallQuery(e.target.value)}
            placeholder="e.g., writeBlock SocketTimeoutException Connection reset by peer"
          />
          <button className="btn btn-primary" type="submit" disabled={searching}>
            <Search size={14} /> {searching ? "Searching..." : "Recall Memories"}
          </button>
        </div>

        {recallResult && (
          <div style={{ marginTop: 16 }}>
            <div style={{ fontSize: 12, color: "var(--text-muted)", marginBottom: 10 }}>
              Source: <span className="mono-chip">{recallResult.retrieval_source}</span> · Embeddings:{" "}
              <span className="mono-chip">{recallResult.embedding_backend}</span>
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              {recallResult.results.map((r, idx) => (
                <div
                  key={idx}
                  style={{
                    padding: 12,
                    borderRadius: 8,
                    border: "1px solid var(--border-subtle)",
                    background: "var(--bg-canvas)",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                    <strong style={{ fontSize: 13.5 }}>{r.title}</strong>
                    <span className="badge badge-plum">Similarity: {(r.similarity_score * 100).toFixed(1)}%</span>
                  </div>
                  <div style={{ display: "flex", gap: 6, flexWrap: "wrap", margin: "6px 0" }}>
                    <SourceBadge sourceType={r.source_type} />
                    <span className="badge badge-neutral">{r.memory_type}</span>
                    {r.incident_id && (
                      <button
                        type="button"
                        className="btn btn-sm"
                        style={{ height: 22, fontSize: 11 }}
                        onClick={() => onOpenIncident && onOpenIncident(r.incident_id)}
                      >
                        {r.incident_id} <ArrowUpRight size={11} />
                      </button>
                    )}
                  </div>
                  <div style={{ fontSize: 12.5, color: "var(--text-secondary)", whiteSpace: "pre-line" }}>{r.summary}</div>
                </div>
              ))}
            </div>
          </div>
        )}
      </form>

      {/* Memory Type Tabs & Filter */}
      <div className="surface-card">
        <div className="tab-bar">
          {MEMORY_SECTIONS.map((sec) => (
            <button
              key={sec.id}
              type="button"
              className={`tab-btn ${activeType === sec.id ? "active" : ""}`}
              onClick={() => setActiveType(sec.id)}
            >
              <span>{sec.label}</span>
              <span className="nav-count">{counts[sec.id] ?? 0}</span>
            </button>
          ))}
        </div>

        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, marginBottom: 14, flexWrap: "wrap" }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Database size={16} color="var(--plum-800)" />
            <span style={{ fontWeight: 600 }}>Retained Records ({filteredRecords.length})</span>
          </div>
          <input
            className="input"
            style={{ maxWidth: 320 }}
            value={filterText}
            onChange={(e) => setFilterText(e.target.value)}
            placeholder="Filter by incident ID, title, or provenance..."
          />
        </div>

        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Memory Type</th>
                <th>Linked Incident</th>
                <th>Summary &amp; Content</th>
                <th>Provenance</th>
                <th>Hindsight Status</th>
                <th>Created</th>
              </tr>
            </thead>
            <tbody>
              {filteredRecords.length === 0 ? (
                <tr>
                  <td colSpan={6} style={{ textAlign: "center", padding: 24, color: "var(--text-muted)" }}>
                    No memory records match the current filter.
                  </td>
                </tr>
              ) : (
                filteredRecords.map((rec) => (
                  <tr key={rec.id}>
                    <td>
                      <span
                        className={`badge ${
                          rec.memory_type === "verified_resolution"
                            ? "badge-resolved"
                            : rec.memory_type === "failed_attempt"
                            ? "badge-critical"
                            : "badge-neutral"
                        }`}
                      >
                        {rec.memory_type.replaceAll("_", " ")}
                      </span>
                    </td>
                    <td>
                      {rec.incident_id ? (
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => onOpenIncident && onOpenIncident(rec.incident_id)}
                        >
                          {rec.incident_id} <ArrowUpRight size={12} />
                        </button>
                      ) : (
                        <span className="mono-chip">{rec.document_id}</span>
                      )}
                    </td>
                    <td style={{ maxWidth: 420 }}>
                      <div style={{ fontWeight: 600, marginBottom: 4 }}>{rec.title}</div>
                      <div style={{ fontSize: 12, color: "var(--text-secondary)", whiteSpace: "pre-line" }}>
                        {rec.content.slice(0, 240)}{rec.content.length > 240 ? "..." : ""}
                      </div>
                    </td>
                    <td style={{ maxWidth: 260 }}>
                      <SourceBadge sourceType={rec.source_type} />
                      <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 4 }}>{rec.provenance}</div>
                    </td>
                    <td>
                      <span className={`badge ${rec.hindsight_status === "retained_hindsight" ? "badge-resolved" : "badge-medium"}`}>
                        {rec.hindsight_status}
                      </span>
                    </td>
                    <td style={{ fontSize: 12, color: "var(--text-muted)", whiteSpace: "nowrap" }}>
                      {new Date(rec.created_at).toLocaleString()}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
