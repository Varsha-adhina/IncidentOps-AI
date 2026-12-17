import React, { useState } from "react";
import { Check, ChevronDown, ChevronRight, Edit3, Terminal, X } from "lucide-react";
import { StatusBadge } from "./Badges";

export default function RecommendationAccordion({
  step,
  incidentId,
  developerName,
  busyStep,
  onDecide,
}) {
  const [expanded, setExpanded] = useState(false);
  const [editing, setEditing] = useState(false);
  const [modifiedText, setModifiedText] = useState(step.modified_action || step.action);
  const [notes, setNotes] = useState("");

  const riskBadgeClass =
    step.risk_level === "high"
      ? "badge-critical"
      : step.risk_level === "medium"
      ? "badge-medium"
      : "badge-low";

  const stateClass =
    step.approval_status === "approved" || step.approval_status === "modified"
      ? "approved"
      : step.approval_status === "rejected"
      ? "rejected"
      : "";

  return (
    <div className={`accordion-item ${stateClass}`}>
      <button
        type="button"
        className="accordion-header"
        onClick={() => setExpanded((prev) => !prev)}
        aria-expanded={expanded}
      >
        <div className="accordion-title-group">
          <span className="step-index">{step.step_order}</span>
          <span className="accordion-title">{step.modified_action || step.action}</span>
        </div>
        <div className="accordion-meta">
          <span className={`badge ${riskBadgeClass}`}>Risk: {step.risk_level}</span>
          <StatusBadge status={step.approval_status} />
          {expanded ? <ChevronDown size={16} color="#6e6166" /> : <ChevronRight size={16} color="#6e6166" />}
        </div>
      </button>

      {expanded && (
        <div className="accordion-body">
          <div style={{ fontSize: 13.5, color: "var(--text-primary)", marginBottom: 10 }}>
            <strong>Explanation:</strong> {step.rationale}
          </div>

          {(step.replaces_failed_action || step.repeats_failed_action) && (
            <div className="banner banner-plum" style={{ fontSize: 12.5, marginBottom: 10 }}>
              {step.replaces_failed_action ? (
                <>
                  <strong>Adapted from Failed Attempt ({step.prior_failed_incident_id}):</strong> Replaced{" "}
                  <em>&quot;{step.replaces_failed_action}&quot;</em> — {step.prior_failed_reason}
                </>
              ) : (
                <>
                  <strong>Repeated Step Justification ({step.prior_failed_incident_id}):</strong>{" "}
                  {step.repeat_justification} (Prior reason: {step.prior_failed_reason})
                </>
              )}
            </div>
          )}

          {step.command_hint && (
            <div style={{ marginBottom: 10 }}>
              <div style={{ fontSize: 11.5, fontWeight: 600, color: "var(--text-muted)", marginBottom: 4 }}>
                <Terminal size={12} style={{ verticalAlign: "middle", marginRight: 5 }} />
                Command Hint (Manual Execution Only)
              </div>
              <pre className="code-block" style={{ margin: 0 }}>{step.command_hint}</pre>
            </div>
          )}

          <div style={{ fontSize: 12.5, color: "var(--text-secondary)", marginBottom: 12 }}>
            <strong>Prerequisites:</strong> {(step.prerequisites || ["None"]).join(" · ")}
          </div>

          {step.developer_notes && (
            <div style={{ fontSize: 12.5, color: "var(--text-secondary)", marginBottom: 10 }}>
              <strong>Reviewer Notes:</strong> {step.developer_notes}
            </div>
          )}

          {editing ? (
            <div style={{ background: "var(--bg-canvas)", padding: 12, borderRadius: 8, border: "1px solid var(--border-subtle)" }}>
              <div className="form-field" style={{ marginBottom: 10 }}>
                <label className="form-label">Modified Action</label>
                <input
                  className="input"
                  value={modifiedText}
                  onChange={(e) => setModifiedText(e.target.value)}
                />
              </div>
              <div className="form-field" style={{ marginBottom: 10 }}>
                <label className="form-label">Review Notes (optional)</label>
                <input
                  className="input"
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="Reason for modification..."
                />
              </div>
              <div style={{ display: "flex", gap: 8 }}>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  disabled={busyStep === step.step_id}
                  onClick={async () => {
                    await onDecide(incidentId, step.step_id, "modified", modifiedText, notes);
                    setEditing(false);
                  }}
                >
                  Save Modification
                </button>
                <button type="button" className="btn btn-sm" onClick={() => setEditing(false)}>
                  Cancel
                </button>
              </div>
            </div>
          ) : (
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <button
                type="button"
                className="btn btn-sage btn-sm"
                disabled={busyStep === step.step_id}
                onClick={() => onDecide(incidentId, step.step_id, "approved", null, notes)}
              >
                <Check size={13} /> Approve
              </button>
              <button
                type="button"
                className="btn btn-sm"
                disabled={busyStep === step.step_id}
                onClick={() => {
                  setModifiedText(step.modified_action || step.action);
                  setEditing(true);
                }}
              >
                <Edit3 size={13} /> Modify
              </button>
              <button
                type="button"
                className="btn btn-rose btn-sm"
                disabled={busyStep === step.step_id}
                onClick={() => onDecide(incidentId, step.step_id, "rejected", null, notes)}
              >
                <X size={13} /> Reject
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
