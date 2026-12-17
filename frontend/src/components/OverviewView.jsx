import React from "react";
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  ResponsiveContainer,
  PieChart,
  Pie,
  Cell,
} from "recharts";
import { ArrowUpRight, CheckCircle2, Clock, Plus, UploadCloud } from "lucide-react";
import { SeverityBadge, StatusBadge } from "./Badges";

const BAR_COLORS = {
  critical: "#4c1934",
  high: "#df8e69",
  medium: "#c8a98e",
  low: "#dfd5c7",
};

export default function OverviewView({ metrics, health, incidents = [], onSelectIncident, onNavigate }) {
  if (!metrics) {
    return <div className="surface-card">Loading operational overview...</div>;
  }

  const { totals, severity_distribution = [], recent_incidents = [], latest_evaluation } = metrics;

  const anomaliesDetected = incidents.filter((i) => i.predicted_label === "Anomaly").length;
  const resolvedPct =
    totals.total_incidents > 0
      ? Math.round((totals.resolved_incidents / totals.total_incidents) * 100)
      : 0;

  const activeCount = Math.max(0, totals.active_incidents - totals.awaiting_approval);
  const progressData =
    totals.total_incidents > 0
      ? [
          { name: "Resolved", value: totals.resolved_incidents, color: "#4c1934" },
          { name: "Awaiting Approval", value: totals.awaiting_approval, color: "#df8e69" },
          { name: "Investigating", value: activeCount, color: "#e3dacd" },
        ].filter((d) => d.value > 0)
      : [{ name: "No Incidents", value: 1, color: "#e3dacd" }];

  // Group recent incidents by date for compact activity timeline
  const timelineMap = {};
  incidents.forEach((inc) => {
    const day = new Date(inc.created_at).toLocaleDateString(undefined, {
      month: "short",
      day: "numeric",
    });
    timelineMap[day] = (timelineMap[day] || 0) + 1;
  });
  const activityData = Object.entries(timelineMap)
    .slice(-7)
    .map(([day, count]) => ({ day, count }));

  const todayLabel = new Date().toLocaleDateString(undefined, {
    weekday: "long",
    month: "short",
    day: "numeric",
  });

  return (
    <div>
      <div className="page-header">
        <div>
          <div className="eyebrow">{todayLabel}</div>
          <h1 className="page-title">
            Operational <em>Overview</em>
          </h1>
          <p className="page-subtitle">
            Monitor active failures, anomaly patterns, human approval queues, and long-term learning health.
          </p>
        </div>
        <div className="header-actions">
          <button className="btn" onClick={() => onNavigate("dataset")}>
            Dataset &amp; Evaluation
          </button>
          <button className="btn btn-primary" onClick={() => onNavigate("upload")}>
            <Plus size={15} /> Analyze Logs
          </button>
        </div>
      </div>

      {/* Asymmetric Editorial KPI Strip */}
      <div className="kpi-strip">
        <div className="kpi-tile hero">
          <div className="kpi-tile-top">
            <span className="kpi-tile-label">Total Incidents</span>
            <button className="kpi-jump" title="Open Incidents" onClick={() => onNavigate("incidents")}>
              <ArrowUpRight size={14} />
            </button>
          </div>
          <div className="kpi-numeral">{totals.total_incidents}</div>
          <div className="kpi-foot">{totals.memory_records} memories retained</div>
        </div>

        <div className="kpi-tile">
          <div className="kpi-tile-top">
            <span className="kpi-tile-label">Active Incidents</span>
            <button className="kpi-jump" title="Filter Active" onClick={() => onNavigate("incidents")}>
              <ArrowUpRight size={14} />
            </button>
          </div>
          <div className="kpi-numeral">{totals.active_incidents}</div>
          <div className="kpi-foot">Under active investigation</div>
        </div>

        <div className="kpi-tile">
          <div className="kpi-tile-top">
            <span className="kpi-tile-label">Anomalies Detected</span>
            <button className="kpi-jump" title="Log Analysis" onClick={() => onNavigate("upload")}>
              <ArrowUpRight size={14} />
            </button>
          </div>
          <div className="kpi-numeral">{anomaliesDetected}</div>
          <div className="kpi-foot">Flagged across ingested traces</div>
        </div>

        <div className="kpi-tile">
          <div className="kpi-tile-top">
            <span className="kpi-tile-label">Resolved</span>
            <button className="kpi-jump" title="Memory Explorer" onClick={() => onNavigate("memory")}>
              <ArrowUpRight size={14} />
            </button>
          </div>
          <div className="kpi-numeral">{totals.resolved_incidents}</div>
          <div className="kpi-foot">{totals.verified_resolutions} verified resolutions</div>
        </div>

        <div className="kpi-tile">
          <div className="kpi-tile-top">
            <span className="kpi-tile-label">Pending Approvals</span>
            <button className="kpi-jump" title="Review Recommendations" onClick={() => onNavigate("recommendations")}>
              <ArrowUpRight size={14} />
            </button>
          </div>
          <div className="kpi-numeral">{totals.awaiting_approval}</div>
          <div className="kpi-foot">Human safety gate active</div>
        </div>
      </div>

      {/* Middle Editorial Row: Severity & Activity Chart + Recent Incidents */}
      <div className="editorial-grid">
        <div className="surface-card" style={{ marginBottom: 0 }}>
          <div className="surface-card-header">
            <div>
              <div className="eyebrow">Distribution</div>
              <h2 className="section-heading">Severity &amp; Incident Activity</h2>
            </div>
            <span className="section-caption">
              {activityData.length > 0
                ? `${activityData.map((a) => `${a.day}: ${a.count}`).join(" · ")}`
                : "No recent daily activity"}
            </span>
          </div>
          <div style={{ width: "100%", height: 225 }}>
            <ResponsiveContainer>
              <BarChart data={severity_distribution} barSize={44}>
                <XAxis dataKey="name" axisLine={false} tickLine={false} tick={{ fill: "#6e6166", fontSize: 12 }} />
                <YAxis allowDecimals={false} axisLine={false} tickLine={false} tick={{ fill: "#86797e", fontSize: 12 }} />
                <Tooltip
                  cursor={{ fill: "#f2ede6" }}
                  contentStyle={{
                    borderRadius: 10,
                    border: "1px solid #e7e0d6",
                    background: "#ffffff",
                    fontSize: 12,
                  }}
                />
                <Bar dataKey="value" radius={[8, 8, 4, 4]}>
                  {severity_distribution.map((entry) => (
                    <Cell key={entry.name} fill={BAR_COLORS[entry.name] || "#4c1934"} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="surface-card" style={{ marginBottom: 0 }}>
          <div className="surface-card-header">
            <div>
              <div className="eyebrow">Recent Activity</div>
              <h2 className="section-heading">Latest Incidents</h2>
            </div>
            <button className="btn btn-sm" onClick={() => onNavigate("incidents")}>
              View all
            </button>
          </div>
          {recent_incidents.length === 0 ? (
            <div style={{ padding: "24px 0", color: "var(--text-muted)", textAlign: "center" }}>
              No incidents ingested yet. Upload logs or import HDFS_v1 traces to begin.
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              {recent_incidents.slice(0, 5).map((inc) => (
                <div
                  key={inc.id}
                  onClick={() => onSelectIncident(inc.id)}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 12,
                    padding: "9px 10px",
                    borderRadius: 10,
                    border: "1px solid var(--border-subtle)",
                    cursor: "pointer",
                  }}
                >
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontWeight: 500, fontSize: 13.5, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {inc.title}
                    </div>
                    <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: 2 }}>
                      <span className="mono-chip" style={{ marginRight: 6 }}>{inc.id}</span>
                      {inc.service}
                    </div>
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: 6, flexShrink: 0 }}>
                    <SeverityBadge severity={inc.severity} />
                    <StatusBadge status={inc.status} />
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Bottom Editorial Row: Activity Timeline + Resolution Progress + Dark System Health */}
      <div className="editorial-grid-bottom">
        <div className="surface-card" style={{ marginBottom: 0 }}>
          <div className="surface-card-header">
            <div>
              <div className="eyebrow">Timeline</div>
              <h2 className="section-heading">Incident Feed</h2>
            </div>
            <Clock size={16} color="var(--text-muted)" />
          </div>
          {recent_incidents.length === 0 ? (
            <p style={{ color: "var(--text-muted)", margin: 0 }}>No incident events recorded yet.</p>
          ) : (
            <div className="timeline">
              {recent_incidents.slice(0, 4).map((inc) => (
                <div
                  key={inc.id}
                  className="timeline-item"
                  style={{ cursor: "pointer" }}
                  onClick={() => onSelectIncident(inc.id)}
                >
                  <div style={{ fontSize: 12.5, fontWeight: 600 }}>{inc.service}</div>
                  <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
                    {inc.predicted_label || "Pending"} · {inc.error_events}/{inc.total_events} error signals
                  </div>
                  <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 3 }}>
                    {new Date(inc.created_at).toLocaleString()}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="surface-card" style={{ marginBottom: 0 }}>
          <div className="surface-card-header">
            <div>
              <div className="eyebrow">Resolution Rate</div>
              <h2 className="section-heading">Case Progress</h2>
            </div>
            <CheckCircle2 size={16} color="var(--plum-800)" />
          </div>
          <div style={{ position: "relative", width: "100%", height: 180 }}>
            <ResponsiveContainer>
              <PieChart>
                <Pie
                  data={progressData}
                  dataKey="value"
                  nameKey="name"
                  cx="50%"
                  cy="52%"
                  innerRadius={54}
                  outerRadius={76}
                  paddingAngle={2}
                >
                  {progressData.map((d) => (
                    <Cell key={d.name} fill={d.color} />
                  ))}
                </Pie>
                <Tooltip />
              </PieChart>
            </ResponsiveContainer>
            <div
              style={{
                position: "absolute",
                inset: 0,
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                justifyContent: "center",
                pointerEvents: "none",
              }}
            >
              <span style={{ fontFamily: "var(--font-display)", fontSize: 32, lineHeight: 1 }}>
                {resolvedPct}%
              </span>
              <span style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>Resolved</span>
            </div>
          </div>
          <div style={{ display: "flex", justifyContent: "center", gap: 14, fontSize: 11.5, color: "var(--text-secondary)", flexWrap: "wrap" }}>
            <span>● Resolved ({totals.resolved_incidents})</span>
            <span style={{ color: "#9b4b28" }}>● Pending ({totals.awaiting_approval})</span>
            <span style={{ color: "#86797e" }}>● Investigating ({activeCount})</span>
          </div>
        </div>

        <div className="dark-health-panel">
          <div>
            <div className="eyebrow">System Status</div>
            <div className="dark-health-stat">
              {health?.hindsight?.connected && health?.groq_configured ? "Operational" : "Active"}
            </div>
            <div style={{ fontSize: 12.5, color: "#d8c4ce", marginBottom: 14 }}>
              {latest_evaluation?.metrics?.hdfs_anomaly_detection?.f1_score != null
                ? `HDFS_v1 F1-Score: ${(latest_evaluation.metrics.hdfs_anomaly_detection.f1_score * 100).toFixed(1)}%`
                : "Ready for log ingestion and investigation"}
            </div>
          </div>

          <div className="dark-health-list">
            <div className="dark-health-item">
              <span>Long-Term Memory</span>
              <span>
                <span className={`status-dot ${health?.hindsight?.connected ? "ok" : "warn"}`} />{" "}
                {health?.hindsight?.connected ? `Live (v${health.hindsight.version})` : "Local Fallback"}
              </span>
            </div>
            <div className="dark-health-item">
              <span>Reasoning Engine</span>
              <span>
                <span className={`status-dot ${health?.groq_configured ? "ok" : "warn"}`} />{" "}
                {health?.groq_configured ? health.groq_model : "Local Fallback"}
              </span>
            </div>
            <div className="dark-health-item">
              <span>Embeddings</span>
              <span>{health?.embedding_backend || "Initializing"}</span>
            </div>
            <div className="dark-health-item">
              <span>HDFS_v1 Dataset</span>
              <span>{health?.hdfs_dataset?.processed_available ? "Subset Ready" : "Pending"}</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
