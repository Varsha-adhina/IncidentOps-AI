import React from "react";

export function SeverityBadge({ severity }) {
  const s = (severity || "low").toLowerCase();
  const map = {
    critical: "badge-critical",
    high: "badge-high",
    medium: "badge-medium",
    low: "badge-low",
  };
  return <span className={`badge ${map[s] || "badge-neutral"}`}>{s}</span>;
}

export function StatusBadge({ status }) {
  const s = (status || "open").toLowerCase();
  let cls = "badge-plum";
  if (s === "resolved" || s === "verified_resolved" || s === "approved" || s === "modified") {
    cls = "badge-resolved";
  } else if (s === "awaiting_approval" || s === "pending") {
    cls = "badge-medium";
  } else if (s === "unresolved" || s === "needs_further_action" || s === "rejected") {
    cls = "badge-critical";
  }
  return <span className={`badge ${cls}`}>{s.replaceAll("_", " ")}</span>;
}

export function SourceBadge({ sourceType }) {
  const map = {
    loghub_hdfs_v1: "LogHub HDFS_v1",
    documented_postmortem: "Documented Postmortem",
    synthetic: "Synthetic Test",
    uploaded_log: "Uploaded Log",
  };
  return <span className="badge badge-neutral">{map[sourceType] || sourceType}</span>;
}
