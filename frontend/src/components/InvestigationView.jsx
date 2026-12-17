import React, { useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Clock,
  FileText,
  History,
  ListChecks,
  Search,
  ShieldCheck,
} from "lucide-react";
import { api } from "../api";
import { SeverityBadge, SourceBadge, StatusBadge } from "./Badges";
import RecommendationAccordion from "./RecommendationAccordion";

const TABS = [
  { id: "summary", label: "Summary", icon: FileText },
  { id: "evidence", label: "Evidence", icon: Search },
  { id: "rca", label: "Root Cause Analysis", icon: AlertTriangle },
  { id: "recommendations", label: "Recommendations", icon: ListChecks },
  { id: "verification", label: "Verification", icon: CheckCircle2 },
  { id: "history", label: "History", icon: History },
];

export default function InvestigationView({ incident, onRefresh, onBack }) {
  const [activeTab, setActiveTab] = useState("summary");
  const [developerName, setDeveloperName] = useState("sre-engineer");
  const [busyStep, setBusyStep] = useState(null);

  const [verifyResolved, setVerifyResolved] = useState(true);
  const [confirmedCause, setConfirmedCause] = useState("");
  const [resolutionSummary, setResolutionSummary] = useState("");
  const [verificationLogs, setVerificationLogs] = useState("");
  const [verifying, setVerifying] = useState(false);
  const [feedbackBanner, setFeedbackBanner] = useState(null);

  if (!incident) {
    return (
      <div className="surface-card">
        Select an incident from Overview or Incidents to open the investigation workspace.
      </div>
    );
  }

  const handleStepDecision = async (incId, stepId, decision, modifiedAction, notes) => {
    setBusyStep(stepId);
    setFeedbackBanner(null);
    try {
      await api.decideStep(incId, stepId, {
        decision,
        developer_name: developerName,
        modified_action: modifiedAction,
        notes: notes || "",
      });
      await onRefresh(incId);
      setFeedbackBanner({ type: "sage", text: `Recommendation ${stepId} marked as ${decision}.` });
    } catch (err) {
      setFeedbackBanner({ type: "rose", text: err.message });
    } finally {
      setBusyStep(null);
    }
  };

  const handleVerify = async (e) => {
    e.preventDefault();
    setVerifying(true);
    setFeedbackBanner(null);
    try {
      const updated = await api.verifyIncident(incident.id, {
        resolved: verifyResolved,
        developer_name: developerName,
        confirmed_root_cause: confirmedCause || undefined,
        resolution_summary: resolutionSummary,
        verification_logs: verificationLogs,
      });
      await onRefresh(incident.id);
      if (updated.verification_status === "verified_resolved") {
        setFeedbackBanner({
          type: "sage",
          text: "Incident verified resolved and retained in long-term memory.",
        });
      } else {
        setFeedbackBanner({
          type: "amber",
          text: `Verification recorded as '${updated.verification_status}'. ${updated.verification_notes}`,
        });
      }
    } catch (err) {
      setFeedbackBanner({ type: "rose", text: err.message });
    } finally {
      setVerifying(false);
    }
  };

  const verifiedHistorical = (incident.similar_incidents || []).filter(
    (m) => m.memory_type === "verified_resolution"
  );

  // Build chronological history timeline
  const historyEvents = [
    {
      time: incident.created_at,
      title: "Incident Ingested & Investigated",
      detail: `Parsed ${incident.total_events} events (${incident.error_events} anomalies) via ${incident.investigation_mode} (${incident.investigation_model}).`,
      badge: incident.predicted_label || "Analyzed",
    },
    ...(incident.feedback_records || []).map((fb) => ({
      time: fb.created_at,
      title: `${fb.action_type.replaceAll("_", " ")} · ${fb.developer_name}`,
      detail: fb.notes || `Decision recorded: ${fb.decision}`,
      badge: fb.decision,
    })),
  ].sort((a, b) => new Date(a.time) - new Date(b.time));

  return (
    <div>
      <div className="page-header">
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginBottom: 8 }}>
            <span className="mono-chip">{incident.id}</span>
            <SeverityBadge severity={incident.severity} />
            <StatusBadge status={incident.status} />
            <SourceBadge sourceType={incident.source_type} />
            <span className="badge badge-neutral">
              Anomaly Score: {(incident.anomaly_score * 100).toFixed(0)}%
            </span>
            {incident.original_label && (
              <span className="badge badge-plum">Dataset Truth: {incident.original_label}</span>
            )}
          </div>
          <h1 className="page-title" style={{ fontSize: 28 }}>{incident.title}</h1>
          <p className="page-subtitle">
            Service: <strong>{incident.service}</strong> · Provenance: {incident.provenance}
          </p>
        </div>
        <button className="btn" onClick={onBack}>
          <ArrowLeft size={14} /> Back to Incidents
        </button>
      </div>

      {feedbackBanner && <div className={`banner banner-${feedbackBanner.type}`}>{feedbackBanner.text}</div>}

      {/* Investigation Workspace Tabs */}
      <div className="tab-bar" role="tablist">
        {TABS.map((t) => {
          const Icon = t.icon;
          return (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={activeTab === t.id}
              className={`tab-btn ${activeTab === t.id ? "active" : ""}`}
              onClick={() => setActiveTab(t.id)}
            >
              <Icon size={15} />
              <span>{t.label}</span>
            </button>
          );
        })}
      </div>

      {/* TAB 1: SUMMARY */}
      {activeTab === "summary" && (
        <div>
          <div className="surface-card">
            <div className="surface-card-header">
              <div>
                <div className="eyebrow">Overview</div>
                <h2 className="section-heading">Investigation Summary</h2>
              </div>
              <StatusBadge status={incident.verification_status} />
            </div>
            <p style={{ margin: "0 0 12px", fontSize: 14 }}>{incident.summary}</p>
            {incident.description && (
              <div className="banner banner-stone" style={{ marginBottom: 12 }}>
                <strong>Reported Context:</strong> {incident.description}
              </div>
            )}
            {incident.final_verified_resolution && (
              <div className="banner banner-sage" style={{ marginBottom: 0 }}>
                <strong>Verified Resolution:</strong> {incident.final_verified_resolution}
              </div>
            )}
          </div>

          <div className="form-grid-2">
            <div className="surface-card">
              <h3 className="section-heading" style={{ marginBottom: 12 }}>Incident Telemetry</h3>
              <div style={{ display: "flex", flexDirection: "column", gap: 8, fontSize: 13 }}>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span style={{ color: "var(--text-muted)" }}>Affected Service</span>
                  <strong>{incident.service}</strong>
                </div>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span style={{ color: "var(--text-muted)" }}>Log Format</span>
                  <span className="mono-chip">{incident.log_format.toUpperCase()}</span>
                </div>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span style={{ color: "var(--text-muted)" }}>Parsed Events / Errors</span>
                  <strong>{incident.total_events} / {incident.error_events}</strong>
                </div>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span style={{ color: "var(--text-muted)" }}>Investigator Engine</span>
                  <span className="mono-chip">{incident.investigation_mode} ({incident.investigation_model})</span>
                </div>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span style={{ color: "var(--text-muted)" }}>Memory Synchronization</span>
                  <span>{incident.hindsight_synced ? "Synchronized with Hindsight" : "Local Memory Store"}</span>
                </div>
              </div>
            </div>

            <div className="surface-card">
              <h3 className="section-heading" style={{ marginBottom: 12 }}>Similar Historical Matches</h3>
              {verifiedHistorical.length > 0 ? (
                verifiedHistorical.slice(0, 2).map((mem, idx) => (
                  <div key={idx} className="banner banner-sage" style={{ fontSize: 12.5 }}>
                    <strong>{mem.title}</strong> ({(mem.similarity_score * 100).toFixed(0)}% match)
                    <div style={{ marginTop: 4, whiteSpace: "pre-line" }}>{mem.summary.slice(0, 220)}</div>
                  </div>
                ))
              ) : (
                <div style={{ fontSize: 13, color: "var(--text-muted)" }}>
                  {(incident.similar_incidents || []).length} historical records recalled. View the History or Root Cause tabs for details.
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* TAB 2: EVIDENCE */}
      {activeTab === "evidence" && (
        <div>
          <div className="surface-card">
            <div className="surface-card-header">
              <div>
                <div className="eyebrow">Patterns &amp; Grouping</div>
                <h2 className="section-heading">Detected Anomaly Signals</h2>
              </div>
              <span className="section-caption">
                {incident.error_events} error signals across {incident.total_events} events
              </span>
            </div>
            {incident.anomalous_patterns?.length ? (
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {incident.anomalous_patterns.map((pat, i) => (
                  <div
                    key={i}
                    style={{
                      padding: "10px 12px",
                      borderRadius: 8,
                      border: "1px solid var(--border-subtle)",
                      background: "var(--bg-canvas)",
                      fontSize: 13,
                    }}
                  >
                    <span className="mono-chip" style={{ marginRight: 8 }}>{pat.pattern}</span>
                    <strong>{pat.count}x</strong> — {pat.description}
                    {pat.sample_lines?.length > 0 && (
                      <span style={{ color: "var(--text-muted)", marginLeft: 8, fontSize: 12 }}>
                        Lines: {pat.sample_lines.join(", ")}
                      </span>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <p style={{ color: "var(--text-muted)", margin: 0 }}>No abnormal error patterns detected.</p>
            )}

            {incident.block_ids?.length > 0 && (
              <div style={{ marginTop: 14, fontSize: 12.5 }}>
                <strong style={{ marginRight: 8 }}>Correlated Block IDs:</strong>
                {incident.block_ids.map((b) => (
                  <span key={b} className="mono-chip" style={{ marginRight: 6 }}>
                    {b}
                  </span>
                ))}
              </div>
            )}
          </div>

          <div className="surface-card">
            <div className="surface-card-header">
              <h2 className="section-heading">Extracted Log Evidence ({incident.evidence_lines?.length || 0} lines)</h2>
            </div>
            <div className="log-viewer">
              {(incident.evidence_lines || []).map((ev) => (
                <div key={ev.id} className={`log-row ${ev.is_anomaly_signal ? "anomaly" : ""}`}>
                  <span className="log-line-num">L{ev.line_number}</span>
                  <span style={{ color: ev.is_anomaly_signal ? "#f4a2aa" : "#c5b5bc", minWidth: 50 }}>
                    {ev.severity}
                  </span>
                  <span style={{ color: "#a8989f", minWidth: 140 }}>{ev.service}</span>
                  <span style={{ wordBreak: "break-word" }}>{ev.raw_line}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: ROOT CAUSE ANALYSIS */}
      {activeTab === "rca" && (
        <div className="surface-card">
          <div className="surface-card-header">
            <div>
              <div className="eyebrow">Diagnosis</div>
              <h2 className="section-heading">Root Cause Hypotheses</h2>
            </div>
          </div>

          {(incident.root_causes || []).map((rc, idx) => (
            <div
              key={idx}
              style={{
                padding: 16,
                borderRadius: 10,
                border: "1px solid var(--border-subtle)",
                background: rc.status === "confirmed" ? "var(--sage-bg)" : "var(--bg-canvas)",
                marginBottom: 12,
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, marginBottom: 8, flexWrap: "wrap" }}>
                <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <span className={`badge ${rc.status === "confirmed" ? "badge-resolved" : "badge-medium"}`}>
                    {rc.status}
                  </span>
                  <span className="badge badge-neutral">{rc.likelihood} likelihood</span>
                </div>
                <span style={{ fontSize: 12.5, fontWeight: 600, color: "var(--plum-800)" }}>
                  Confidence: {(rc.confidence * 100).toFixed(0)}%
                </span>
              </div>

              <div className="progress-track" style={{ marginBottom: 10 }}>
                <div className="progress-fill" style={{ width: `${Math.round(rc.confidence * 100)}%` }} />
              </div>

              <div style={{ fontSize: 15, fontWeight: 600, marginBottom: 6 }}>{rc.cause}</div>
              <div style={{ fontSize: 13.5, color: "var(--text-secondary)", marginBottom: 8 }}>{rc.reasoning}</div>
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                Supporting Evidence Lines:{" "}
                {(rc.evidence_lines || []).map((ln) => (
                  <span key={ln} className="mono-chip" style={{ marginRight: 5 }}>L{ln}</span>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* TAB 4: RECOMMENDATIONS */}
      {activeTab === "recommendations" && (
        <div className="surface-card">
          <div className="surface-card-header">
            <div>
              <div className="eyebrow">Human-in-the-Loop Remediation</div>
              <h2 className="section-heading">Recommended Troubleshooting Steps</h2>
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <span style={{ fontSize: 12, color: "var(--text-muted)" }}>Reviewer:</span>
              <input
                className="input"
                style={{ width: 150, height: 32, padding: "4px 10px", fontSize: 12.5 }}
                value={developerName}
                onChange={(e) => setDeveloperName(e.target.value)}
              />
            </div>
          </div>

          <div className="banner banner-amber" style={{ fontSize: 12.5 }}>
            <ShieldCheck size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
            Safety Gate: Automated command execution is disabled. Expand each step to inspect rationale, command hints, and approve, modify, or reject.
          </div>

          {(incident.failed_attempt_insights || []).length > 0 && (
            <div className="banner banner-plum" style={{ fontSize: 12.5 }}>
              <strong>Previous Failed Attempt Warning:</strong>
              {incident.failed_attempt_insights.map((fa, idx) => (
                <div key={idx} style={{ marginTop: 4 }}>
                  <span className="mono-chip" style={{ marginRight: 6 }}>{fa.failed_incident_id}</span>
                  Action: <strong>{(fa.failed_actions || []).join("; ") || "None recorded"}</strong> — Reason:{" "}
                  {fa.failure_reason}
                </div>
              ))}
            </div>
          )}

          {(incident.recommendations || []).map((step) => (
            <RecommendationAccordion
              key={step.step_id}
              step={step}
              incidentId={incident.id}
              developerName={developerName}
              busyStep={busyStep}
              onDecide={handleStepDecision}
            />
          ))}
        </div>
      )}

      {/* TAB 5: VERIFICATION */}
      {activeTab === "verification" && (
        <form className="surface-card" onSubmit={handleVerify}>
          <div className="surface-card-header">
            <div>
              <div className="eyebrow">Outcome &amp; Learning</div>
              <h2 className="section-heading">Resolution Verification</h2>
            </div>
            <StatusBadge status={incident.verification_status} />
          </div>

          <div className="form-grid-2">
            <div className="form-field">
              <label className="form-label">Verification Outcome</label>
              <select
                className="select"
                value={verifyResolved ? "true" : "false"}
                onChange={(e) => setVerifyResolved(e.target.value === "true")}
              >
                <option value="true">Confirmed Resolved (Store Verified Resolution)</option>
                <option value="false">Not Resolved / Attempt Failed (Store Failed Attempt)</option>
              </select>
            </div>
            <div className="form-field">
              <label className="form-label">Confirmed Root Cause (optional)</label>
              <input
                className="input"
                value={confirmedCause}
                onChange={(e) => setConfirmedCause(e.target.value)}
                placeholder={incident.root_causes?.[0]?.cause || "Confirm root cause..."}
              />
            </div>
          </div>

          <div className="form-field">
            <label className="form-label">Resolution Notes</label>
            <input
              className="input"
              value={resolutionSummary}
              onChange={(e) => setResolutionSummary(e.target.value)}
              placeholder="Document what resolved the failure or why the attempt did not succeed..."
              required
            />
          </div>

          <div className="form-field">
            <label className="form-label">
              Follow-Up Verification Logs (optional — checked automatically for lingering errors)
            </label>
            <textarea
              className="textarea"
              style={{ minHeight: 110 }}
              value={verificationLogs}
              onChange={(e) => setVerificationLogs(e.target.value)}
              placeholder="Paste post-remediation log lines or test output..."
            />
          </div>

          <button className="btn btn-primary" type="submit" disabled={verifying}>
            <CheckCircle2 size={15} /> {verifying ? "Submitting Verification..." : "Submit Verification & Retain Memory"}
          </button>
        </form>
      )}

      {/* TAB 6: HISTORY */}
      {activeTab === "history" && (
        <div className="form-grid-2">
          <div className="surface-card">
            <div className="surface-card-header">
              <div>
                <div className="eyebrow">Audit Trail</div>
                <h2 className="section-heading">Incident &amp; Feedback Timeline</h2>
              </div>
              <Clock size={16} color="var(--text-muted)" />
            </div>
            <div className="timeline">
              {historyEvents.map((ev, idx) => (
                <div key={idx} className="timeline-item">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                    <strong style={{ fontSize: 13 }}>{ev.title}</strong>
                    <StatusBadge status={ev.badge} />
                  </div>
                  <div style={{ fontSize: 12.5, color: "var(--text-secondary)", marginTop: 4 }}>{ev.detail}</div>
                  <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
                    {new Date(ev.time).toLocaleString()}
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="surface-card">
            <div className="surface-card-header">
              <div>
                <div className="eyebrow">Recalled Context</div>
                <h2 className="section-heading">Similar Historical Incidents</h2>
              </div>
            </div>
            {(incident.similar_incidents || []).length === 0 ? (
              <p style={{ color: "var(--text-muted)", margin: 0 }}>No similar historical incidents recalled.</p>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                {incident.similar_incidents.map((mem, i) => (
                  <div
                    key={i}
                    style={{
                      padding: 12,
                      borderRadius: 8,
                      border: "1px solid var(--border-subtle)",
                      background: "var(--bg-canvas)",
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 8, marginBottom: 6 }}>
                      <strong style={{ fontSize: 13 }}>{mem.title}</strong>
                      <span className="badge badge-plum">{(mem.similarity_score * 100).toFixed(0)}%</span>
                    </div>
                    <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 6 }}>
                      <SourceBadge sourceType={mem.source_type} />
                      <span className="badge badge-neutral">{mem.memory_type}</span>
                      <span className="mono-chip">{mem.memory_source}</span>
                    </div>
                    <div style={{ fontSize: 12, color: "var(--text-secondary)", whiteSpace: "pre-line" }}>
                      {mem.summary}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
