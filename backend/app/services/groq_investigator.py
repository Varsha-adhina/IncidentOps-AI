"""Groq-powered incident investigation, root cause analysis, and safe recommendation engine."""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.core.config import get_settings
from app.services.embeddings import cosine_similarity, get_embedding_service
from app.services.kb_loader import match_kb_entries
from app.services.log_processor import ProcessedLogBundle

logger = logging.getLogger(__name__)

_INC_ID_RE = re.compile(r"\b(INC-\d{8}-[A-Z0-9]+)\b")
_WORD_RE = re.compile(r"[a-zA-Z0-9_]+")
_STOPWORDS = {
    "the", "and", "for", "with", "between", "from", "into", "that", "this",
    "affected", "involved", "check", "validate", "verify", "inspect", "collect",
    "monitor", "run", "test", "metrics", "status", "using", "via", "after",
}

_ALTERNATIVE_HDFS_STEPS: List[Dict[str, Any]] = [
    {
        "category": "disk_io",
        "relevant_patterns": {"write_pipeline_failure", "network_timeout", "incomplete_block_sequence", "resource_exhaustion", "checksum_or_corruption"},
        "action": "Inspect DataNode disk I/O wait, queue depth, and volume free space on affected hosts",
        "command_hint": "iostat -xz 1 5 && df -h",
        "rationale": "Disk saturation or stalled volume flushes frequently trigger HDFS write-pipeline timeouts even when basic network connectivity is healthy.",
        "risk_level": "low",
        "prerequisites": ["SSH or host metrics access to target DataNode"],
    },
    {
        "category": "datanode_logs_timeouts",
        "relevant_patterns": {"network_timeout", "write_pipeline_failure", "incomplete_block_sequence", "exception_trace", "block_lifecycle_abort"},
        "action": "Search DataNode logs for SocketTimeoutException, PacketResponder, and writeBlock exceptions",
        "command_hint": "grep -iE 'SocketTimeoutException|writeBlock|PacketResponder' /var/log/hadoop/hdfs/*.log",
        "rationale": "Confirms whether downstream DataNodes emitted socket read timeouts or mirror write failures during block transfer.",
        "risk_level": "low",
        "prerequisites": ["Read-only access to DataNode log directory"],
    },
    {
        "category": "network_latency",
        "relevant_patterns": {"network_timeout", "write_pipeline_failure", "incomplete_block_sequence"},
        "action": "Inspect kernel TCP retransmits, socket states, and NIC errors between DataNode peers",
        "command_hint": "ss -ti && netstat -s | grep -i retrans",
        "rationale": "Captures packet drops, MTU mismatches, and socket buffer pressure at the OS network stack level.",
        "risk_level": "low",
        "prerequisites": ["Host diagnostic access"],
    },
    {
        "category": "hdfs_pipeline",
        "relevant_patterns": {"write_pipeline_failure", "incomplete_block_sequence", "block_lifecycle_abort", "checksum_or_corruption", "resource_exhaustion"},
        "action": "Check DataNode xceiver thread utilization and HDFS replication pipeline health via cluster report",
        "command_hint": "hdfs dfsadmin -report",
        "rationale": "Exhausted dfs.datanode.max.transfer.threads or dead/stale DataNodes stall PacketResponder ACKs across the replication pipeline.",
        "risk_level": "low",
        "prerequisites": ["HDFS read/admin CLI access"],
    },
    {
        "category": "hdfs_pipeline",
        "relevant_patterns": {"block_lifecycle_abort", "checksum_or_corruption", "premature_block_deletion"},
        "action": "Run read-only HDFS fsck on the affected block IDs to verify replica locations and corruption state",
        "command_hint": "hdfs fsck / -files -blocks -locations",
        "rationale": "Determines whether affected blocks are under-replicated, missing, or pinned on a degraded DataNode.",
        "risk_level": "low",
        "prerequisites": ["HDFS CLI read access"],
    },
]

_ALTERNATIVE_GENERIC_STEPS: List[Dict[str, Any]] = [
    {
        "category": "host_runtime",
        "relevant_patterns": {"resource_exhaustion", "exception_trace", "http_5xx", "network_timeout"},
        "action": "Inspect host CPU, memory pressure, file descriptor limits, and recent OOM/kernel events",
        "command_hint": "free -m && ulimit -n && dmesg -T | tail -n 50",
        "rationale": "Rules out host-level resource exhaustion or kernel throttling before repeating upstream checks.",
        "risk_level": "low",
        "prerequisites": ["Read-only host access"],
    },
    {
        "category": "db_pool_locks",
        "relevant_patterns": {"resource_exhaustion", "http_5xx"},
        "action": "Inspect active database connection pool utilization and blocking lock queries",
        "command_hint": "SELECT pid, now() - query_start AS duration, state, query FROM pg_stat_activity WHERE state != 'idle' ORDER BY duration DESC;",
        "rationale": "Identifies long-running queries or lock contention exhausting worker connection pools.",
        "risk_level": "low",
        "prerequisites": ["Read-only database monitoring role"],
    },
    {
        "category": "network_latency",
        "relevant_patterns": {"network_timeout", "http_5xx"},
        "action": "Inspect upstream socket timeouts, TCP retransmits, and service health endpoints",
        "command_hint": "ss -ti && curl -sSf http://localhost/health",
        "rationale": "Isolates transport-layer timeouts between the service and upstream dependencies.",
        "risk_level": "low",
        "prerequisites": ["Host diagnostic access"],
    },
]


SYSTEM_PROMPT = """You are a senior Site Reliability Engineer (SRE) and Incident Response Investigator.
Analyze the incoming log evidence, detected anomaly patterns, retrieved historical memories, and prior failed attempts.

STRICT RELIABILITY, LEARNING & SAFETY RULES:
1. NEVER hallucinate historical incidents. Only cite historical incidents explicitly supplied in `retrieved_memories`, `prior_failed_attempts`, or `kb_matches`, and preserve their exact `source_type` and `provenance`.
2. NEVER claim a root cause is "confirmed" unless the log evidence directly proves it without ambiguity; otherwise mark status as "possible" and explain uncertainty.
3. Every root cause MUST cite exact `evidence_lines` (integer line numbers present in the supplied log evidence).
4. LEARN FROM `prior_failed_attempts`:
   - Compare every candidate recommendation against `prior_failed_attempts[*].failed_actions` and `rejected_actions`.
   - NEVER blindly repeat an action that failed or left a similar prior incident unresolved.
   - Prefer alternative troubleshooting steps that investigate different failure layers (e.g., disk I/O, thread/GC saturation, fsck replica state, TCP retransmits, lock contention).
   - If repeating a previously failed action is genuinely necessary, you MUST set `"repeats_failed_action": true`, `"prior_failed_incident_id": "<INC-...>"`, `"prior_failed_reason": "<prior failure reason>"`, and `"repeat_justification": "<explicit explanation of why repeating is necessary AND what is different this time>"`.
   - When a step replaces or pivots away from a prior failed action, populate `"replaces_failed_action"`, `"prior_failed_incident_id"`, and `"prior_failed_reason"`.
   - Reference the prior failed incident ID and reason in `summary` and relevant `root_causes[*].reasoning`.
5. Ensure `recommendations` are **distinct and non-overlapping**:
   - NEVER output two steps that investigate the same diagnostic layer (for example, do not recommend two separate disk I/O checks or two separate network latency checks).
   - Select 3 to 4 complementary steps grounded directly in the observed log evidence (`evidence_lines` and `anomalous_patterns`), investigating distinct failure layers relevant to the evidence (e.g., Disk I/O health, DataNode logs/socket timeouts, Network latency/connectivity, HDFS replication pipeline health, or service DB/runtime checks). Do NOT blindly add irrelevant categories.
6. NEVER recommend executing destructive commands automatically. Every state-changing or destructive step MUST have `risk_level` set to "medium" or "high" and note human approval required.
7. REQUIRE STRONG LOG EVIDENCE FOR OPERATIONAL ACTIONS:
   - NEVER recommend HDFS maintenance mode, decommissioning, daemon/node restarts, safemode leave, lease recovery, or configuration changes unless the log evidence directly establishes that specific action is warranted (e.g., Connection refused / dead DataNode for restart/decommission, SafeModeException for safemode leave).
   - When evidence is insufficient or only shows INFO/incomplete-sequence signals without concrete node failure, prefer **read-only diagnostic checks** only.
8. Output ONLY valid JSON matching the exact schema below.

Required JSON schema:
{
  "summary": "Concise 2-4 sentence technical summary mentioning relevant prior failed attempts or verified resolutions if present.",
  "root_causes": [
    {
      "cause": "Clear statement of root cause",
      "likelihood": "high|medium|low",
      "confidence": 0.0 to 1.0,
      "status": "possible|confirmed",
      "evidence_lines": [1, 2],
      "reasoning": "Why the evidence points here, what uncertainty remains, and any relevant prior failed attempt context"
    }
  ],
  "recommendations": [
    {
      "step_order": 1,
      "action": "Concrete troubleshooting or remediation action",
      "command_hint": "Safe diagnostic or gated command",
      "rationale": "Why this step is recommended based on logs/memories and how it avoids or adapts past failed attempts",
      "risk_level": "low|medium|high",
      "prerequisites": ["Prerequisite 1"],
      "replaces_failed_action": null,
      "repeats_failed_action": false,
      "repeat_justification": null,
      "prior_failed_incident_id": null,
      "prior_failed_reason": null
    }
  ]
}"""


def _parse_line_list(text: str, prefix: str) -> List[str]:
    for line in text.splitlines():
        if line.strip().lower().startswith(prefix.lower()):
            raw_val = line.split(":", 1)[1].strip()
            if not raw_val or raw_val.lower() in {"none", "none recorded", "n/a"}:
                return []
            return [part.strip() for part in raw_val.split(";") if part.strip()]
    return []


def _parse_line_value(text: str, prefix: str) -> str:
    for line in text.splitlines():
        if line.strip().lower().startswith(prefix.lower()):
            return line.split(":", 1)[1].strip()
    return ""


def _extract_failed_attempts(recalled_memories: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Extract structured failed-attempt records from recalled Hindsight/fallback memories."""
    failed: List[Dict[str, Any]] = []
    seen = set()

    for m in recalled_memories:
        mem_type = (m.get("memory_type") or "").lower()
        tags = [str(t).lower() for t in (m.get("tags") or [])]
        summary = m.get("summary") or ""
        if mem_type != "failed_attempt" and "unsuccessful_attempt" not in tags and "ATTEMPT FAILED" not in summary:
            continue

        meta = m.get("metadata") or {}
        inc_id = m.get("incident_id") or meta.get("incident_id")
        if not inc_id:
            for candidate in (m.get("document_id") or "", summary, m.get("provenance") or ""):
                match = _INC_ID_RE.search(candidate)
                if match:
                    inc_id = match.group(1)
                    break

        failed_actions: List[str] = []
        raw_failed_json = meta.get("failed_actions_json") or meta.get("approved_actions_json")
        if raw_failed_json:
            try:
                parsed_list = json.loads(raw_failed_json) if isinstance(raw_failed_json, str) else raw_failed_json
                if isinstance(parsed_list, list):
                    failed_actions = [str(x).strip() for x in parsed_list if str(x).strip()]
            except Exception:
                pass
        if not failed_actions:
            failed_actions = _parse_line_list(summary, "Approved Actions Performed:")

        rejected_actions: List[str] = []
        raw_rej_json = meta.get("rejected_actions_json")
        if raw_rej_json:
            try:
                parsed_rej = json.loads(raw_rej_json) if isinstance(raw_rej_json, str) else raw_rej_json
                if isinstance(parsed_rej, list):
                    rejected_actions = [str(x).strip() for x in parsed_rej if str(x).strip()]
            except Exception:
                pass
        if not rejected_actions:
            rejected_actions = _parse_line_list(summary, "Rejected Actions:")

        failure_reason = (
            str(meta.get("failure_reason") or "").strip()
            or _parse_line_value(summary, "Failure/Verification Reason:")
            or _parse_line_value(summary, "Resolution / Notes:")
            or "Previous verification reported the incident remained unresolved."
        )

        dedup_key = (inc_id or m.get("document_id"), tuple(failed_actions), failure_reason)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        failed.append({
            "failed_incident_id": inc_id or (m.get("document_id") or "unknown-incident"),
            "document_id": m.get("document_id"),
            "title": m.get("title"),
            "similarity_score": m.get("similarity_score", 0.0),
            "failed_actions": failed_actions,
            "rejected_actions": rejected_actions,
            "failure_reason": failure_reason,
            "provenance": m.get("provenance", ""),
            "memory_source": m.get("memory_source", ""),
        })

    return failed


def _action_tokens(text: str) -> set[str]:
    synonym_map = {
        "connectivity": "network",
        "latency": "network",
        "ping": "network",
        "traceroute": "network",
        "validate": "check",
        "collect": "check",
        "datanodes": "datanode",
        "nodes": "node",
    }
    tokens = set()
    for raw in _WORD_RE.findall((text or "").lower()):
        if raw in _STOPWORDS or len(raw) < 2:
            continue
        tokens.add(synonym_map.get(raw, raw))
    return tokens


def _actions_match(proposed: str, failed_action: str, failed_vec: Optional[List[float]] = None) -> bool:
    """Detect whether a proposed recommendation duplicates a previously failed action."""
    p_clean = (proposed or "").strip().lower()
    f_clean = (failed_action or "").strip().lower()
    if not p_clean or not f_clean:
        return False
    if p_clean == f_clean or p_clean in f_clean or f_clean in p_clean:
        return True

    p_toks = _action_tokens(p_clean)
    f_toks = _action_tokens(f_clean)
    jaccard = len(p_toks & f_toks) / max(1, len(p_toks | f_toks)) if (p_toks and f_toks) else 0.0
    if jaccard >= 0.55:
        return True

    if failed_vec is not None:
        embedder = get_embedding_service()
        p_vec = embedder.embed_one(proposed)
        sim = cosine_similarity(p_vec, failed_vec)
        if sim >= 0.85 or (sim >= 0.78 and jaccard >= 0.45):
            return True

    return False


def _find_matching_failed_attempt(
    action_text: str,
    failed_attempts: List[Dict[str, Any]],
    failed_action_vecs: Dict[str, List[float]],
) -> Optional[Tuple[Dict[str, Any], str]]:
    for fa in failed_attempts:
        for failed_action in fa.get("failed_actions", []) + fa.get("rejected_actions", []):
            if _actions_match(action_text, failed_action, failed_action_vecs.get(failed_action)):
                return fa, failed_action
    return None


def _classify_diagnostic_category(action: str, command_hint: str = "") -> str:
    """Classify a recommendation step into its primary diagnostic domain to prevent duplicate checks."""
    text = f"{action} {command_hint}".lower()
    if any(k in text for k in ("iostat", "df -h", "df -i", "disk i/o", "disk space", "disk latency", "disk usage", "volume free", "no space left")):
        return "disk_io"
    if any(k in text for k in ("ping", "traceroute", "network latency", "network connectivity", "ss -ti", "netstat", "tcp retransmit", "nic error", "mtu", "connection refused", "connection reset", "port 50010")):
        return "network_latency"
    if any(k in text for k in ("datanode log", "sockettimeout", "socket timeout", "/var/log", "*.log", "stack trace")) or ("log" in text and "packetresponder" in text):
        return "datanode_logs_timeouts"
    if any(k in text for k in ("dfsadmin", "fsck", "xceiver", "transfer.threads", "replication pipeline", "recoverlease", "safemode", "hdfs debug")):
        return "hdfs_pipeline"
    if any(k in text for k in ("pg_stat_activity", "pg_terminate", "queuepool", "statement_timeout", "deadlock", "database lock", "pool_size")):
        return "db_pool_locks"
    if any(k in text for k in ("free -m", "ulimit", "dmesg", "oom", "memory pressure", "gc pause", "heap")):
        return "host_runtime"
    return "other"


def _steps_overlap(
    step_a: Dict[str, Any],
    step_b: Dict[str, Any],
    vec_a: Optional[List[float]] = None,
    vec_b: Optional[List[float]] = None,
) -> bool:
    """Return True if two recommendation steps in the same incident are duplicate or highly overlapping."""
    act_a = step_a.get("action", "")
    act_b = step_b.get("action", "")
    if _actions_match(act_a, act_b, vec_b if vec_a is not None else None):
        return True

    cat_a = step_a.get("category") or _classify_diagnostic_category(act_a, step_a.get("command_hint", ""))
    cat_b = step_b.get("category") or _classify_diagnostic_category(act_b, step_b.get("command_hint", ""))
    single_focus_cats = {"disk_io", "network_latency", "datanode_logs_timeouts", "db_pool_locks", "host_runtime"}
    if cat_a == cat_b and cat_a in single_focus_cats:
        # Allow a high-risk remediation step alongside a low-risk read-only diagnostic if actions don't match
        risk_a = step_a.get("risk_level", "low")
        risk_b = step_b.get("risk_level", "low")
        if (risk_a == "low" and risk_b == "low") or (risk_a == risk_b):
            return True
    return False


def _select_evidence_relevant_alternatives(
    bundle: ProcessedLogBundle,
    kb_matches: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Select candidate diagnostic steps relevant to the observed log evidence rather than adding all categories."""
    is_hdfs = (
        bool(bundle.block_ids)
        or "hdfs" in bundle.primary_service.lower()
        or "datanode" in bundle.primary_service.lower()
        or "namenode" in bundle.primary_service.lower()
    )
    observed_patterns = {p.get("pattern", "") for p in (bundle.anomalous_patterns or [])}
    evidence_text = " ".join(e.message.lower() for e in bundle.evidence_events[:25])

    candidates: List[Dict[str, Any]] = []
    source_bank = _ALTERNATIVE_HDFS_STEPS if is_hdfs else _ALTERNATIVE_GENERIC_STEPS
    for step in source_bank:
        rel_pats = step.get("relevant_patterns") or set()
        if not observed_patterns or (observed_patterns & rel_pats):
            candidates.append(dict(step))

    # Prioritize steps matching specific observed signals in raw evidence text
    def _evidence_priority(step: Dict[str, Any]) -> int:
        cat = step.get("category", "other")
        score = 0
        if cat == "disk_io" and any(k in evidence_text for k in ("space", "disk", "writeblock", "receiving block", "checksum")):
            score += 3
        if cat == "datanode_logs_timeouts" and any(k in evidence_text for k in ("timeout", "packetresponder", "writeblock", "exception")):
            score += 3
        if cat == "network_latency" and any(k in evidence_text for k in ("sockettimeout", "connection reset", "connection refused", "timeout", "50010")):
            score += 3
        if cat == "hdfs_pipeline" and any(k in evidence_text for k in ("blk_", "replicate", "delete", "safemode", "checksum", "packetresponder")):
            score += 2
        if cat == "db_pool_locks" and any(k in evidence_text for k in ("queuepool", "deadlock", "503", "pool", "lock")):
            score += 3
        return -score

    candidates.sort(key=_evidence_priority)

    for kb in kb_matches:
        if kb.get("pattern_score", 0.0) < 0.35:
            continue
        kb_svc = (kb.get("service") or "").lower()
        if is_hdfs and "hdfs" not in kb_svc:
            continue
        for step in kb.get("recommended_steps", []):
            if _classify_operational_action(step.get("action", ""), step.get("command_hint", ""), step.get("risk_level", "low")) is not None:
                continue
            candidates.append(dict(step))

    return candidates


def _classify_operational_action(action: str, command_hint: str = "", risk_level: str = "low") -> Optional[str]:
    """Identify state-changing or operational actions requiring strong direct log evidence."""
    text = f"{action} {command_hint}".lower()
    if any(k in text for k in ("maintenance mode", "decommission", "refreshnodes")):
        return "maintenance_or_decommission"
    if any(k in text for k in ("safemode leave", "exit safemode")):
        return "safemode_leave"
    if any(k in text for k in ("recoverlease", "debug recover")):
        return "lease_recovery"
    if any(k in text for k in ("pg_terminate_backend", "terminate blocking", "kill query")):
        return "terminate_backend"
    if any(k in text for k in ("restart", "reboot", "shutdown", "rolling restart")):
        return "restart_service"
    if any(k in text for k in ("setconf", "statement_timeout", "pool_size", "max_overflow", "increase dfs.client.socket-timeout", "increase hdfs client socket timeout", "adjust statement_timeout", "modify configuration")):
        return "config_change"
    if (risk_level or "").lower() == "high":
        return "high_risk_operational"
    return None


def _has_strong_operational_evidence(op_type: str, bundle: ProcessedLogBundle) -> bool:
    """Return True only when raw log evidence strongly justifies the specific operational action."""
    if bundle.predicted_label == "Normal" and bundle.error_events == 0:
        return False

    evidence_text = " ".join(
        f"{e.severity} {e.message}" for e in bundle.evidence_events
    ).lower()

    if op_type == "maintenance_or_decommission":
        return bundle.error_events > 0 and any(
            k in evidence_text
            for k in ("connection refused", "volume failure", "datanode dead", "shutting down", "checksumexception")
        )
    if op_type == "restart_service":
        return bundle.error_events > 0 and any(
            k in evidence_text
            for k in ("connection refused", "outofmemoryerror", "fatal", "service unavailable", "503")
        )
    if op_type == "safemode_leave":
        return bundle.error_events > 0 and ("safemodeexception" in evidence_text or "safe mode" in evidence_text)
    if op_type == "lease_recovery":
        return bundle.error_events > 0 and any(
            k in evidence_text
            for k in ("leaseexpiredexception", "alreadybeingcreatedexception", "is not valid")
        )
    if op_type == "terminate_backend":
        return bundle.error_events > 0 and any(
            k in evidence_text for k in ("deadlock", "queuepool", "lock contention")
        )
    if op_type == "config_change":
        timeout_hits = sum(
            1
            for e in bundle.evidence_events
            if e.is_anomaly_signal and any(k in e.message.lower() for k in ("timeout", "timed out", "queuepool"))
        )
        return timeout_hits >= 2
    return False


def _gate_unsupported_operational_steps(
    recommendations: List[Dict[str, Any]],
    failed_attempts: List[Dict[str, Any]],
    bundle: ProcessedLogBundle,
    kb_matches: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Replace unsupported operational/state-changing actions with read-only diagnostic checks."""
    if not recommendations:
        return recommendations

    embedder = get_embedding_service()
    all_failed_strs = [
        act
        for fa in failed_attempts
        for act in (fa.get("failed_actions", []) + fa.get("rejected_actions", []))
    ]
    failed_vecs = dict(zip(all_failed_strs, embedder.embed_texts(all_failed_strs))) if all_failed_strs else {}
    alt_pool = _select_evidence_relevant_alternatives(bundle, kb_matches)
    alt_vecs = embedder.embed_texts([c.get("action", "") for c in alt_pool]) if alt_pool else []

    gated: List[Dict[str, Any]] = []
    gated_vecs: List[List[float]] = []

    for rec in recommendations:
        item = dict(rec)
        op_type = _classify_operational_action(
            item.get("action", ""),
            item.get("command_hint", ""),
            item.get("risk_level", "low"),
        )
        if op_type is not None and not _has_strong_operational_evidence(op_type, bundle):
            if bundle.predicted_label == "Normal" and bundle.error_events == 0:
                continue

            replacement = None
            rep_vec = None
            for cand, cand_vec in zip(alt_pool, alt_vecs):
                if _classify_operational_action(cand.get("action", ""), cand.get("command_hint", ""), cand.get("risk_level", "low")) is not None:
                    continue
                cand_action = cand.get("action", "")
                if _find_matching_failed_attempt(cand_action, failed_attempts, failed_vecs) is not None:
                    continue
                if any(_steps_overlap(cand, ex, cand_vec, ex_vec) for ex, ex_vec in zip(gated, gated_vecs)):
                    continue
                replacement = _normalize_recommendations([cand])[0]
                rep_vec = cand_vec
                break

            if replacement is not None and rep_vec is not None:
                # Preserve any failed-attempt attribution if this slot replaced a failed action
                if item.get("replaces_failed_action"):
                    replacement["replaces_failed_action"] = item["replaces_failed_action"]
                    replacement["prior_failed_incident_id"] = item.get("prior_failed_incident_id")
                    replacement["prior_failed_reason"] = item.get("prior_failed_reason")
                replacement["rationale"] = (
                    f"{replacement['rationale']} (Preferred read-only diagnostic over '{item.get('action')}' "
                    f"because current log evidence does not establish operational intervention.)"
                )
                gated.append(replacement)
                gated_vecs.append(rep_vec)
            continue

        gated.append(item)
        gated_vecs.append(embedder.embed_one(item.get("action", "")))

    if not gated and bundle.predicted_label == "Normal" and bundle.error_events == 0:
        gated = _normalize_recommendations([
            {
                "step_order": 1,
                "action": "No operational intervention warranted; perform read-only observability verification if needed.",
                "command_hint": "hdfs dfsadmin -report",
                "rationale": "Current logs show no errors or node failures; prefer read-only verification over maintenance or restarts.",
                "risk_level": "low",
                "prerequisites": ["Read-only cluster access"],
            }
        ])

    return _deduplicate_recommendations(gated)


def _deduplicate_recommendations(recommendations: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Filter out duplicate or highly overlapping recommendations within the same incident."""
    if len(recommendations) <= 1:
        return recommendations

    embedder = get_embedding_service()
    vecs = embedder.embed_texts([r.get("action", "") for r in recommendations])

    kept: List[Dict[str, Any]] = []
    kept_vecs: List[List[float]] = []

    for rec, vec in zip(recommendations, vecs):
        duplicate_idx = None
        for idx, (existing, ex_vec) in enumerate(zip(kept, kept_vecs)):
            if _steps_overlap(rec, existing, vec, ex_vec):
                duplicate_idx = idx
                break

        if duplicate_idx is None:
            kept.append(rec)
            kept_vecs.append(vec)
        else:
            # Prefer keeping whichever step carries failed-attempt attribution or a concrete command hint
            existing = kept[duplicate_idx]
            rec_priority = (
                bool(rec.get("replaces_failed_action") or rec.get("repeats_failed_action")),
                bool(rec.get("command_hint")),
            )
            ex_priority = (
                bool(existing.get("replaces_failed_action") or existing.get("repeats_failed_action")),
                bool(existing.get("command_hint")),
            )
            if rec_priority > ex_priority:
                kept[duplicate_idx] = rec
                kept_vecs[duplicate_idx] = vec

    for idx, step in enumerate(kept, start=1):
        step["step_order"] = idx
    return kept


def _reconcile_recommendations_with_failed_attempts(
    recommendations: List[Dict[str, Any]],
    failed_attempts: List[Dict[str, Any]],
    bundle: ProcessedLogBundle,
    kb_matches: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Ensure recommendations never blindly repeat unsuccessful actions or duplicate steps."""
    recommendations = _deduplicate_recommendations(recommendations)
    if not failed_attempts:
        return recommendations

    all_failed_strs = [
        act
        for fa in failed_attempts
        for act in (fa.get("failed_actions", []) + fa.get("rejected_actions", []))
    ]
    embedder = get_embedding_service()
    vecs = embedder.embed_texts(all_failed_strs) if all_failed_strs else []
    failed_action_vecs = dict(zip(all_failed_strs, vecs))

    alt_pool = _select_evidence_relevant_alternatives(bundle, kb_matches)
    alt_vecs = embedder.embed_texts([c.get("action", "") for c in alt_pool]) if alt_pool else []

    existing_steps = list(recommendations)
    existing_vecs = embedder.embed_texts([r.get("action", "") for r in existing_steps]) if existing_steps else []

    def _pop_unused_alternative(current_list: List[Dict[str, Any]], current_vecs: List[List[float]]) -> Optional[Tuple[Dict[str, Any], List[float]]]:
        taken_steps = current_list + existing_steps
        taken_vecs = current_vecs + existing_vecs
        for cand, cand_vec in zip(alt_pool, alt_vecs):
            cand_action = cand.get("action", "")
            if _find_matching_failed_attempt(cand_action, failed_attempts, failed_action_vecs) is not None:
                continue
            if any(_steps_overlap(cand, t_step, cand_vec, t_vec) for t_step, t_vec in zip(taken_steps, taken_vecs)):
                continue
            existing_steps.append(cand)
            existing_vecs.append(cand_vec)
            return dict(cand), cand_vec
        return None

    reconciled: List[Dict[str, Any]] = []
    reconciled_vecs: List[List[float]] = []
    for rec in recommendations:
        item = dict(rec)
        action_text = item.get("action", "")
        item_vec = embedder.embed_one(action_text)
        match = _find_matching_failed_attempt(action_text, failed_attempts, failed_action_vecs)

        if match is not None:
            fa, matched_action = match
            inc_id = fa["failed_incident_id"]
            reason = fa["failure_reason"]
            llm_just = (item.get("repeat_justification") or "").strip()

            # Check if LLM explicitly justified why repeating is necessary AND what is different this time
            if item.get("repeats_failed_action") and len(llm_just) >= 20:
                item["prior_failed_incident_id"] = item.get("prior_failed_incident_id") or inc_id
                item["prior_failed_reason"] = item.get("prior_failed_reason") or reason
                if item.get("risk_level") == "low":
                    item["risk_level"] = "medium"
                if not any("approval" in p.lower() for p in item.get("prerequisites", [])):
                    item["prerequisites"] = ["Human approval required before execution", *item.get("prerequisites", [])]
                reconciled.append(item)
                reconciled_vecs.append(item_vec)
                continue

            # Otherwise avoid blindly repeating: substitute an untested alternative step when available
            popped = _pop_unused_alternative(reconciled, reconciled_vecs)
            if popped is not None:
                alt, alt_vec = popped
                alt_norm = _normalize_recommendations([alt])[0]
                alt_norm["step_order"] = item.get("step_order", alt_norm["step_order"])
                alt_norm["replaces_failed_action"] = matched_action
                alt_norm["prior_failed_incident_id"] = inc_id
                alt_norm["prior_failed_reason"] = reason
                alt_norm["repeats_failed_action"] = False
                alt_norm["rationale"] = (
                    f"{alt_norm['rationale']} (Alternative chosen instead of repeating '{matched_action}' "
                    f"from prior unresolved incident {inc_id}: {reason})"
                )
                reconciled.append(alt_norm)
                reconciled_vecs.append(alt_vec)
                continue

            # If no unused alternative remains, allow repeating ONLY with explicit justification & difference
            reason_lower = reason.lower()
            if "not executed" in reason_lower or "never executed" in reason_lower:
                diff_note = (
                    f"Prior incident {inc_id} remained unresolved because '{matched_action}' was approved but never executed; "
                    f"this time, execute the diagnostic with concrete host/IP targets from the current logs and verify output before proceeding."
                )
            else:
                diff_note = (
                    f"No untested alternative diagnostics remain after '{matched_action}' failed to resolve {inc_id} ({reason}); "
                    f"this time, pair execution with live packet/I/O correlation on the current block IDs and escalate if no improvement is observed."
                )
            item["repeats_failed_action"] = True
            item["prior_failed_incident_id"] = inc_id
            item["prior_failed_reason"] = reason
            item["repeat_justification"] = diff_note
            item["rationale"] = f"{item.get('rationale', '')} [Repeat Warning — {inc_id}: {diff_note}]".strip()
            if item.get("risk_level") == "low":
                item["risk_level"] = "medium"
            if not any("approval" in p.lower() for p in item.get("prerequisites", [])):
                item["prerequisites"] = ["Human approval required before execution", *item.get("prerequisites", [])]
            reconciled.append(item)
            reconciled_vecs.append(item_vec)
        else:
            if item.get("replaces_failed_action") and not item.get("prior_failed_incident_id") and failed_attempts:
                item["prior_failed_incident_id"] = failed_attempts[0]["failed_incident_id"]
                item["prior_failed_reason"] = failed_attempts[0]["failure_reason"]
            reconciled.append(item)
            reconciled_vecs.append(item_vec)

    return _deduplicate_recommendations(reconciled)


def _supplement_distinct_evidence_steps(
    recommendations: List[Dict[str, Any]],
    failed_attempts: List[Dict[str, Any]],
    bundle: ProcessedLogBundle,
    kb_matches: List[Dict[str, Any]],
    min_steps: int = 3,
) -> List[Dict[str, Any]]:
    """Ensure anomalous incidents have diverse, evidence-grounded steps after duplicate filtering."""
    if (bundle.predicted_label == "Normal" and bundle.error_events == 0) or len(recommendations) >= min_steps:
        return recommendations

    candidates = _select_evidence_relevant_alternatives(bundle, kb_matches)
    if not candidates:
        return recommendations

    embedder = get_embedding_service()
    all_failed_strs = [
        act
        for fa in failed_attempts
        for act in (fa.get("failed_actions", []) + fa.get("rejected_actions", []))
    ]
    failed_vecs = dict(zip(all_failed_strs, embedder.embed_texts(all_failed_strs))) if all_failed_strs else {}
    cand_vecs = embedder.embed_texts([c.get("action", "") for c in candidates])

    result = list(recommendations)
    result_vecs = embedder.embed_texts([r.get("action", "") for r in result]) if result else []

    for cand, cand_vec in zip(candidates, cand_vecs):
        if len(result) >= min_steps:
            break
        cand_action = cand.get("action", "")
        if _find_matching_failed_attempt(cand_action, failed_attempts, failed_vecs) is not None:
            continue
        if any(_steps_overlap(cand, ex, cand_vec, ex_vec) for ex, ex_vec in zip(result, result_vecs)):
            continue
        norm_step = _normalize_recommendations([cand])[0]
        result.append(norm_step)
        result_vecs.append(cand_vec)

    for idx, step in enumerate(result, start=1):
        step["step_order"] = idx
    return result


def _enrich_summary_and_causes_with_failed_attempts(
    summary: str,
    root_causes: List[Dict[str, Any]],
    failed_attempts: List[Dict[str, Any]],
) -> Tuple[str, List[Dict[str, Any]]]:
    """Ensure the previous failed incident ID and reason are always surfaced in investigation results."""
    if not failed_attempts:
        return summary, root_causes

    primary_fa = failed_attempts[0]
    inc_id = primary_fa["failed_incident_id"]
    reason = primary_fa["failure_reason"]
    failed_acts = "; ".join(primary_fa.get("failed_actions") or ["No approved action recorded"])

    if inc_id not in summary:
        summary = (
            f"{summary} [Prior Failed Attempt {inc_id}: '{failed_acts}' did not resolve the incident — {reason}]"
        ).strip()

    updated_causes = []
    for idx, rc in enumerate(root_causes):
        item = dict(rc)
        if idx == 0 and inc_id not in (item.get("reasoning") or ""):
            item["reasoning"] = (
                f"{item.get('reasoning', '')} Note: Similar prior incident {inc_id} remained unresolved "
                f"after '{failed_acts}' ({reason})."
            ).strip()
        item.setdefault("prior_failed_incident_id", inc_id)
        item.setdefault("prior_failed_reason", reason)
        updated_causes.append(item)

    return summary, updated_causes


def _build_evidence_context(
    bundle: ProcessedLogBundle,
    recalled_memories: List[Dict[str, Any]],
    failed_attempts: List[Dict[str, Any]],
    kb_matches: List[Dict[str, Any]],
    hindsight_reflection: Optional[str],
) -> str:
    evidence_lines = [
        f"L{ev.line_number} [{ev.severity}] ({ev.service}) {f'[{ev.block_id}] ' if ev.block_id else ''}{ev.message[:280]}"
        for ev in bundle.evidence_events[:40]
    ]
    memory_snippets = [
        {
            "document_id": m.get("document_id"),
            "incident_id": m.get("incident_id"),
            "title": m.get("title"),
            "memory_type": m.get("memory_type"),
            "source_type": m.get("source_type"),
            "provenance": m.get("provenance"),
            "similarity_score": m.get("similarity_score"),
            "summary": (m.get("summary") or "")[:1000],
        }
        for m in recalled_memories[:8]
    ]
    kb_snippets = [
        {
            "kb_id": k.get("kb_id"),
            "title": k.get("title"),
            "source_type": k.get("source_type"),
            "provenance": k.get("provenance"),
            "root_cause": k.get("root_cause"),
            "pattern_score": k.get("pattern_score"),
        }
        for k in kb_matches[:3]
    ]
    payload = {
        "log_summary": bundle.summary_text,
        "predicted_label": bundle.predicted_label,
        "anomaly_score": bundle.anomaly_score,
        "primary_service": bundle.primary_service,
        "block_ids": bundle.block_ids[:10],
        "anomalous_patterns": bundle.anomalous_patterns[:8],
        "evidence_lines": evidence_lines,
        "prior_failed_attempts": failed_attempts,
        "retrieved_memories": memory_snippets,
        "kb_matches": kb_snippets,
        "hindsight_reflection": hindsight_reflection,
    }
    return json.dumps(payload, indent=2)


def _normalize_recommendations(raw_recs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    normalized: List[Dict[str, Any]] = []
    for idx, rec in enumerate(raw_recs, start=1):
        risk = str(rec.get("risk_level", "medium")).lower()
        if risk not in {"low", "medium", "high"}:
            risk = "medium"
        prereqs = rec.get("prerequisites") or []
        if isinstance(prereqs, str):
            prereqs = [prereqs]
        if risk in {"medium", "high"} and not any("approval" in p.lower() for p in prereqs):
            prereqs = ["Human approval required before execution", *prereqs]
        normalized.append({
            "step_id": rec.get("step_id") or f"STEP-{uuid.uuid4().hex[:6].upper()}",
            "step_order": int(rec.get("step_order") or idx),
            "action": str(rec.get("action") or "Inspect service logs and system metrics"),
            "command_hint": str(rec.get("command_hint") or ""),
            "rationale": str(rec.get("rationale") or "Derived from anomaly evidence"),
            "risk_level": risk,
            "prerequisites": prereqs,
            "approval_status": "pending",
            "modified_action": None,
            "developer_notes": "",
            "replaces_failed_action": rec.get("replaces_failed_action"),
            "repeats_failed_action": bool(rec.get("repeats_failed_action", False)),
            "repeat_justification": rec.get("repeat_justification"),
            "prior_failed_incident_id": rec.get("prior_failed_incident_id"),
            "prior_failed_reason": rec.get("prior_failed_reason"),
        })
    return normalized


def _normalize_root_causes(raw_causes: List[Dict[str, Any]], valid_lines: List[int]) -> List[Dict[str, Any]]:
    valid_set = set(valid_lines)
    normalized: List[Dict[str, Any]] = []
    for rc in raw_causes:
        lines = [int(x) for x in (rc.get("evidence_lines") or []) if isinstance(x, int) or str(x).isdigit()]
        filtered_lines = [ln for ln in lines if ln in valid_set] or valid_lines[:3]
        conf = float(rc.get("confidence", 0.5))
        conf = round(max(0.05, min(0.95, conf)), 2)
        status = str(rc.get("status", "possible")).lower()
        if status not in {"possible", "confirmed"}:
            status = "possible"
        likelihood = str(rc.get("likelihood", "medium")).lower()
        if likelihood not in {"high", "medium", "low"}:
            likelihood = "high" if conf >= 0.7 else ("medium" if conf >= 0.45 else "low")
        item: Dict[str, Any] = {
            "cause": str(rc.get("cause") or "Undetermined failure pattern"),
            "likelihood": likelihood,
            "confidence": conf,
            "status": status,
            "evidence_lines": filtered_lines,
            "reasoning": str(rc.get("reasoning") or ""),
        }
        if rc.get("prior_failed_incident_id"):
            item["prior_failed_incident_id"] = rc["prior_failed_incident_id"]
        if rc.get("prior_failed_reason"):
            item["prior_failed_reason"] = rc["prior_failed_reason"]
        normalized.append(item)
    return normalized


def _deterministic_investigation(
    bundle: ProcessedLogBundle,
    recalled_memories: List[Dict[str, Any]],
    failed_attempts: List[Dict[str, Any]],
    kb_matches: List[Dict[str, Any]],
    fallback_reason: str,
) -> Dict[str, Any]:
    """Evidence-grounded investigation when Groq/Ollama LLM is unavailable or unconfigured."""
    anomaly_lines = [e.line_number for e in bundle.evidence_events if e.is_anomaly_signal]
    if not anomaly_lines:
        anomaly_lines = [e.line_number for e in bundle.evidence_events[:4]]

    root_causes: List[Dict[str, Any]] = []
    recommendations: List[Dict[str, Any]] = []

    if bundle.predicted_label == "Normal" and bundle.error_events == 0:
        root_causes.append({
            "cause": "No failure anomaly detected; log sequence matches normal execution invariants.",
            "likelihood": "low",
            "confidence": 0.82,
            "status": "possible",
            "evidence_lines": anomaly_lines[:3],
            "reasoning": f"Zero error/exception signals found across {bundle.total_events} events. ({fallback_reason})",
        })
        recommendations.append({
            "step_order": 1,
            "action": "No remediation required; continue routine observability monitoring.",
            "command_hint": "",
            "rationale": "All parsed events are informational/normal with no exception signatures.",
            "risk_level": "low",
            "prerequisites": ["None"],
        })
    else:
        for kb in kb_matches[:2]:
            conf = round(min(0.82, 0.45 + 0.4 * kb.get("pattern_score", 0.3)), 2)
            root_causes.append({
                "cause": kb["root_cause"],
                "likelihood": "high" if conf >= 0.7 else "medium",
                "confidence": conf,
                "status": "possible",
                "evidence_lines": anomaly_lines[:5],
                "reasoning": (
                    f"Matched pattern signatures from {kb['kb_id']} ({kb['source_type']}: {kb['provenance']}). "
                    f"Marked 'possible' pending operator verification. ({fallback_reason})"
                ),
            })
            if not recommendations:
                recommendations.extend(kb.get("recommended_steps", []))

        for mem in recalled_memories[:3]:
            if mem.get("memory_type") == "verified_resolution" and mem.get("similarity_score", 0) >= 0.35:
                root_causes.append({
                    "cause": f"Historical recurring pattern: {mem.get('title')}",
                    "likelihood": "high" if mem["similarity_score"] >= 0.65 else "medium",
                    "confidence": round(min(0.85, mem["similarity_score"]), 2),
                    "status": "possible",
                    "evidence_lines": anomaly_lines[:4],
                    "reasoning": (
                        f"Retrieved verified historical memory ({mem.get('document_id')}, "
                        f"source={mem.get('source_type')}, similarity={mem.get('similarity_score')})."
                    ),
                })

        if not root_causes:
            pat_summary = ", ".join(p["pattern"] for p in bundle.anomalous_patterns[:3]) or "error_events"
            root_causes.append({
                "cause": f"Anomalous execution in {bundle.primary_service} exhibiting {pat_summary}.",
                "likelihood": "medium",
                "confidence": 0.52,
                "status": "possible",
                "evidence_lines": anomaly_lines[:5],
                "reasoning": f"Detected {bundle.error_events} error signals without an exact prior KB match. ({fallback_reason})",
            })

        if not recommendations:
            recommendations = [
                {
                    "step_order": 1,
                    "action": f"Inspect full stack traces and host resource metrics for service '{bundle.primary_service}'.",
                    "command_hint": "df -h && free -m && tail -n 100 /var/log/syslog",
                    "rationale": "Establishes whether disk, memory, or network saturation triggered the observed exceptions.",
                    "risk_level": "low",
                    "prerequisites": ["Read-only host or observability access"],
                },
                {
                    "step_order": 2,
                    "action": "Verify downstream connectivity and restart affected worker only after capturing thread/heap diagnostics.",
                    "command_hint": "systemctl status <service>  # restart requires human approval",
                    "rationale": "Prevents losing diagnostic state before confirming the root cause.",
                    "risk_level": "medium",
                    "prerequisites": ["Human approval required", "Captured diagnostic snapshot"],
                },
            ]

    norm_recs = _normalize_recommendations(recommendations)
    norm_recs = _gate_unsupported_operational_steps(norm_recs, failed_attempts, bundle, kb_matches)
    if bundle.predicted_label != "Normal" or bundle.error_events > 0:
        norm_recs = _reconcile_recommendations_with_failed_attempts(norm_recs, failed_attempts, bundle, kb_matches)
        norm_recs = _gate_unsupported_operational_steps(norm_recs, failed_attempts, bundle, kb_matches)
        norm_recs = _supplement_distinct_evidence_steps(norm_recs, failed_attempts, bundle, kb_matches)
    else:
        norm_recs = _deduplicate_recommendations(norm_recs)

    norm_causes = _normalize_root_causes(root_causes, [e.line_number for e in bundle.evidence_events])
    summary = f"{bundle.summary_text} [Deterministic Evidence Analysis: {fallback_reason}]"
    summary, norm_causes = _enrich_summary_and_causes_with_failed_attempts(summary, norm_causes, failed_attempts)

    return {
        "summary": summary,
        "root_causes": norm_causes,
        "recommendations": norm_recs,
        "investigation_mode": "deterministic_fallback",
        "investigation_model": "rule-kb-embedding-analyzer",
    }


def _extract_json_block(text: str) -> Dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.endswith("```"):
            cleaned = cleaned.rsplit("```", 1)[0]
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)


def _finalize_llm_result(
    parsed: Dict[str, Any],
    *,
    bundle: ProcessedLogBundle,
    failed_attempts: List[Dict[str, Any]],
    kb_matches: List[Dict[str, Any]],
    valid_lines: List[int],
    mode: str,
    model_name: str,
) -> Dict[str, Any]:
    norm_causes = _normalize_root_causes(parsed.get("root_causes") or [], valid_lines)
    norm_recs = _normalize_recommendations(parsed.get("recommendations") or [])
    norm_recs = _gate_unsupported_operational_steps(norm_recs, failed_attempts, bundle, kb_matches)
    norm_recs = _reconcile_recommendations_with_failed_attempts(norm_recs, failed_attempts, bundle, kb_matches)
    norm_recs = _gate_unsupported_operational_steps(norm_recs, failed_attempts, bundle, kb_matches)
    if bundle.predicted_label != "Normal" or bundle.error_events > 0:
        norm_recs = _supplement_distinct_evidence_steps(norm_recs, failed_attempts, bundle, kb_matches)
    summary = str(parsed.get("summary") or bundle.summary_text)
    summary, norm_causes = _enrich_summary_and_causes_with_failed_attempts(summary, norm_causes, failed_attempts)
    return {
        "summary": summary,
        "root_causes": norm_causes,
        "recommendations": norm_recs,
        "investigation_mode": mode,
        "investigation_model": model_name,
    }


def investigate_incident(
    bundle: ProcessedLogBundle,
    recalled_memories: List[Dict[str, Any]],
    hindsight_reflection: Optional[str] = None,
) -> Dict[str, Any]:
    """Investigate an incident via Groq API, falling back to Ollama or deterministic analyzer."""
    settings = get_settings()
    combined_text = "\n".join(e.raw_line for e in bundle.evidence_events[:40])
    kb_matches = match_kb_entries(combined_text, bundle.primary_service)
    failed_attempts = _extract_failed_attempts(recalled_memories)
    prompt_context = _build_evidence_context(
        bundle, recalled_memories, failed_attempts, kb_matches, hindsight_reflection
    )
    valid_lines = [e.line_number for e in bundle.evidence_events] or [1]

    # 1. Try Groq API if configured
    if settings.groq_api_key and settings.groq_api_key.strip():
        from groq import Groq

        client = Groq(api_key=settings.groq_api_key.strip(), timeout=settings.groq_timeout_seconds)
        last_err = ""
        for model_name in [settings.groq_model, settings.groq_fallback_model]:
            if not model_name:
                continue
            try:
                completion = client.chat.completions.create(
                    model=model_name,
                    temperature=0.15,
                    max_tokens=1800,
                    response_format={"type": "json_object"},
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": f"Investigate this incident:\n{prompt_context}"},
                    ],
                )
                raw_content = completion.choices[0].message.content or "{}"
                parsed = _extract_json_block(raw_content)
                return _finalize_llm_result(
                    parsed,
                    bundle=bundle,
                    failed_attempts=failed_attempts,
                    kb_matches=kb_matches,
                    valid_lines=valid_lines,
                    mode="groq_llm",
                    model_name=model_name,
                )
            except Exception as exc:
                last_err = str(exc)
                logger.warning("Groq call with model %s failed: %s", model_name, exc)
        fallback_reason = f"Groq API failed ({last_err}); local fallback used."
    else:
        fallback_reason = "GROQ_API_KEY not configured; set GROQ_API_KEY in .env to enable Groq LLM synthesis."

    # 2. Try local Ollama fallback if running (fast 1s tag probe before chat)
    if settings.ollama_base_url:
        try:
            probe = httpx.get(f"{settings.ollama_base_url.rstrip('/')}/api/tags", timeout=1.0)
            if probe.status_code == 200:
                resp = httpx.post(
                    f"{settings.ollama_base_url.rstrip('/')}/api/chat",
                    json={
                        "model": settings.ollama_model,
                        "stream": False,
                        "format": "json",
                        "messages": [
                            {"role": "system", "content": SYSTEM_PROMPT},
                            {"role": "user", "content": f"Investigate this incident:\n{prompt_context}"},
                        ],
                    },
                    timeout=15.0,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    raw_content = data.get("message", {}).get("content", "{}")
                    parsed = _extract_json_block(raw_content)
                    return _finalize_llm_result(
                        parsed,
                        bundle=bundle,
                        failed_attempts=failed_attempts,
                        kb_matches=kb_matches,
                        valid_lines=valid_lines,
                        mode="ollama_local",
                        model_name=settings.ollama_model,
                    )
        except Exception:
            pass

    # 3. Deterministic evidence + KB + Hindsight fallback
    return _deterministic_investigation(bundle, recalled_memories, failed_attempts, kb_matches, fallback_reason)
