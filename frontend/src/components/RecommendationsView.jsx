import React, { useEffect, useState } from "react";
import { ArrowUpRight, ShieldCheck } from "lucide-react";
import { api } from "../api";
import { SeverityBadge, StatusBadge } from "./Badges";
import RecommendationAccordion from "./RecommendationAccordion";

export default function RecommendationsView({ incidents = [], onOpenIncident, onGlobalRefresh }) {
  const [details, setDetails] = useState([]);
  const [loading, setLoading] = useState(false);
  const [statusFilter, setStatusFilter] = useState("pending");
  const [developerName, setDeveloperName] = useState("sre-engineer");
  const [busyStep, setBusyStep] = useState(null);
  const [banner, setBanner] = useState(null);

  const loadDetails = async () => {
    if (!incidents.length) {
      setDetails([]);
      return;
    }
    setLoading(true);
    try {
      const slice = incidents.slice(0, 12);
      const fetched = await Promise.all(slice.map((inc) => api.getIncident(inc.id)));
      setDetails(fetched);
    } catch (err) {
      setBanner({ type: "rose", text: err.message });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadDetails();
  }, [incidents.length]);

  const handleDecide = async (incId, stepId, decision, modifiedAction, notes) => {
    setBusyStep(stepId);
    setBanner(null);
    try {
      await api.decideStep(incId, stepId, {
        decision,
        developer_name: developerName,
        modified_action: modifiedAction,
        notes: notes || "",
      });
      await Promise.all([loadDetails(), onGlobalRefresh()]);
      setBanner({ type: "sage", text: `Step ${stepId} on ${incId} updated to '${decision}'.` });
    } catch (err) {
      setBanner({ type: "rose", text: err.message });
    } finally {
      setBusyStep(null);
    }
  };

  const filteredGroups = details
    .map((inc) => ({
      incident: inc,
      steps: (inc.recommendations || []).filter((s) =>
        statusFilter === "all" ? true : s.approval_status === statusFilter
      ),
    }))
    .filter((g) => g.steps.length > 0);

  return (
    <div>
      <div className="page-header">
        <div>
          <div className="eyebrow">Action Queue</div>
          <h1 className="page-title">
            Remediation <em>Recommendations</em>
          </h1>
          <p className="page-subtitle">
            Review, approve, modify, or reject proposed troubleshooting steps across active investigations.
          </p>
        </div>
        <div className="header-actions">
          <select
            className="select"
            style={{ width: 185 }}
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="pending">Pending Approval</option>
            <option value="approved">Approved</option>
            <option value="modified">Modified</option>
            <option value="rejected">Rejected</option>
            <option value="all">All Steps</option>
          </select>
          <input
            className="input"
            style={{ width: 150 }}
            value={developerName}
            onChange={(e) => setDeveloperName(e.target.value)}
            placeholder="Reviewer"
          />
        </div>
      </div>

      <div className="banner banner-amber" style={{ fontSize: 12.5 }}>
        <ShieldCheck size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
        Human Approval Required: Steps remain collapsed by default. Automated execution is disabled across all risk levels.
      </div>

      {banner && <div className={`banner banner-${banner.type}`}>{banner.text}</div>}

      {loading ? (
        <div className="surface-card">Loading recommendations across incidents...</div>
      ) : filteredGroups.length === 0 ? (
        <div className="surface-card" style={{ color: "var(--text-muted)", textAlign: "center", padding: 32 }}>
          No recommendations matching filter &quot;{statusFilter}&quot;.
        </div>
      ) : (
        filteredGroups.map(({ incident, steps }) => (
          <div key={incident.id} className="surface-card">
            <div className="surface-card-header">
              <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                <span className="mono-chip">{incident.id}</span>
                <SeverityBadge severity={incident.severity} />
                <StatusBadge status={incident.status} />
                <strong style={{ fontSize: 14 }}>{incident.title}</strong>
              </div>
              <button className="btn btn-sm" onClick={() => onOpenIncident(incident.id)}>
                Open Workspace <ArrowUpRight size={13} />
              </button>
            </div>

            {steps.map((step) => (
              <RecommendationAccordion
                key={step.step_id}
                step={step}
                incidentId={incident.id}
                developerName={developerName}
                busyStep={busyStep}
                onDecide={handleDecide}
              />
            ))}
          </div>
        ))
      )}
    </div>
  );
}
