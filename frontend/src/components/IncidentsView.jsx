import React, { useMemo, useState } from "react";
import { Plus, Search } from "lucide-react";
import { SeverityBadge, SourceBadge, StatusBadge } from "./Badges";

export default function IncidentsView({ incidents = [], searchQuery = "", onSearchChange, onOpenIncident, onNavigate }) {
  const [severityFilter, setSeverityFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");

  const filtered = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return incidents.filter((inc) => {
      if (severityFilter && inc.severity !== severityFilter) return false;
      if (statusFilter && inc.status !== statusFilter) return false;
      if (!q) return true;
      return (
        inc.id.toLowerCase().includes(q) ||
        inc.title.toLowerCase().includes(q) ||
        inc.service.toLowerCase().includes(q) ||
        (inc.provenance || "").toLowerCase().includes(q)
      );
    });
  }, [incidents, searchQuery, severityFilter, statusFilter]);

  return (
    <div>
      <div className="page-header">
        <div>
          <div className="eyebrow">Explorer</div>
          <h1 className="page-title">
            Incident <em>Registry</em>
          </h1>
          <p className="page-subtitle">
            Search and filter active investigations, uploaded logs, and LogHub HDFS_v1 sequences.
          </p>
        </div>
        <button className="btn btn-primary" onClick={() => onNavigate("upload")}>
          <Plus size={15} /> Upload Logs
        </button>
      </div>

      <div className="surface-card">
        <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center", marginBottom: 16 }}>
          <div style={{ position: "relative", flex: "1 1 260px" }}>
            <Search
              size={15}
              style={{ position: "absolute", left: 11, top: "50%", transform: "translateY(-50%)", color: "var(--text-muted)" }}
            />
            <input
              className="input"
              style={{ paddingLeft: 34 }}
              value={searchQuery}
              onChange={(e) => onSearchChange(e.target.value)}
              placeholder="Search by Incident ID, service, or title..."
            />
          </div>

          <select
            className="select"
            style={{ width: 170 }}
            value={severityFilter}
            onChange={(e) => setSeverityFilter(e.target.value)}
          >
            <option value="">All Severities</option>
            <option value="critical">Critical</option>
            <option value="high">High</option>
            <option value="medium">Medium</option>
            <option value="low">Low</option>
          </select>

          <select
            className="select"
            style={{ width: 190 }}
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="">All Statuses</option>
            <option value="awaiting_approval">Awaiting Approval</option>
            <option value="investigating">Investigating</option>
            <option value="resolved">Resolved</option>
            <option value="unresolved">Unresolved</option>
          </select>
        </div>

        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Incident ID</th>
                <th>Title</th>
                <th>Service</th>
                <th>Severity</th>
                <th>Status</th>
                <th>Provenance</th>
                <th>Created</th>
              </tr>
            </thead>
            <tbody>
              {filtered.length === 0 ? (
                <tr>
                  <td colSpan={7} style={{ textAlign: "center", padding: 28, color: "var(--text-muted)" }}>
                    No matching incidents found. Adjust filters or analyze a new log file.
                  </td>
                </tr>
              ) : (
                filtered.map((inc) => (
                  <tr key={inc.id} className="clickable" onClick={() => onOpenIncident(inc.id)}>
                    <td>
                      <span className="mono-chip">{inc.id}</span>
                    </td>
                    <td style={{ fontWeight: 500, maxWidth: 320 }}>{inc.title}</td>
                    <td>{inc.service}</td>
                    <td>
                      <SeverityBadge severity={inc.severity} />
                    </td>
                    <td>
                      <StatusBadge status={inc.status} />
                    </td>
                    <td>
                      <SourceBadge sourceType={inc.source_type} />
                    </td>
                    <td style={{ fontSize: 12, color: "var(--text-muted)", whiteSpace: "nowrap" }}>
                      {new Date(inc.created_at).toLocaleString()}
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
