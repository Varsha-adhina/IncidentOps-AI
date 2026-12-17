"""End-to-end 10-step incident response pipeline orchestration."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.db.models import FeedbackRecord, Incident, LogEvidence
from app.services.groq_investigator import investigate_incident
from app.services.hindsight_memory import get_memory_service
from app.services.log_processor import process_logs


def _generate_incident_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"INC-{stamp}-{uuid.uuid4().hex[:6].upper()}"


def create_and_investigate_incident(
    db: Session,
    *,
    title: Optional[str],
    description: str,
    raw_content: str,
    filename: Optional[str] = None,
    explicit_format: Optional[str] = None,
    service_override: Optional[str] = None,
    source_type: str = "uploaded_log",
    provenance: str = "User uploaded incident logs",
    dataset_origin: str = "user_upload",
    original_label: Optional[str] = None,
) -> Incident:
    """Execute Steps 1-6 of the pipeline: Ingest -> Parse -> Recall -> Investigate -> Store."""
    bundle = process_logs(
        raw_content,
        filename=filename,
        explicit_format=explicit_format,
    )
    service_name = (service_override or "").strip() or bundle.primary_service
    incident_id = _generate_incident_id()
    resolved_title = (title or "").strip() or f"{service_name} {bundle.predicted_label} Incident ({bundle.log_format.upper()})"

    # Step 3: Retrieve historical memories from Hindsight + local embeddings
    memory = get_memory_service()
    query_text = (
        f"Title: {resolved_title}\n"
        f"Service: {service_name}\n"
        f"Description: {description}\n"
        f"Summary: {bundle.summary_text}\n"
        f"Patterns: {', '.join(p['pattern'] for p in bundle.anomalous_patterns)}\n"
        f"Sample errors: {' | '.join(e.message[:140] for e in bundle.evidence_events if e.is_anomaly_signal)[:600]}"
    )
    recall_payload = memory.recall_similar(db, query=query_text, limit=5, exclude_incident_id=incident_id)
    failed_memories = memory.recall_failed_attempts(db, query=query_text, limit=3, exclude_incident_id=incident_id)

    # Merge general/verified memories with explicitly recalled failed-attempt memories (deduplicated)
    recalled_memories: List[Dict[str, Any]] = []
    seen_keys = set()
    for m in recall_payload["results"] + failed_memories:
        key = (m.get("document_id"), m.get("memory_type"), m.get("incident_id"))
        if key in seen_keys:
            continue
        seen_keys.add(key)
        recalled_memories.append(m)

    reflection = memory.reflect_on_incident(
        query=(
            f"Based on past incidents (including both verified resolutions and unsuccessful attempts), "
            f"what root causes, alternative steps, and pitfalls apply to: {bundle.summary_text}"
        ),
        context=f"Service={service_name}, Severity={bundle.severity}",
    )

    # Step 4-6: Groq-powered (or fallback) investigation, RCA, and safe recommendations
    investigation = investigate_incident(
        bundle=bundle,
        recalled_memories=recalled_memories,
        hindsight_reflection=reflection,
    )

    # Determine initial status: if recommendations require review, await human approval
    status = "awaiting_approval" if investigation["recommendations"] else "investigating"
    if bundle.predicted_label == "Normal" and bundle.error_events == 0:
        status = "investigating"

    doc_id = f"incident-{incident_id}"
    incident = Incident(
        id=incident_id,
        title=resolved_title,
        description=description,
        service=service_name,
        severity=bundle.severity,
        status=status,
        source_type=source_type,
        provenance=provenance,
        dataset_origin=dataset_origin,
        original_label=original_label,
        predicted_label=bundle.predicted_label,
        anomaly_score=bundle.anomaly_score,
        block_ids=bundle.block_ids,
        raw_file_name=filename,
        log_format=bundle.log_format,
        total_events=bundle.total_events,
        error_events=bundle.error_events,
        anomalous_patterns=bundle.anomalous_patterns,
        summary=investigation["summary"],
        investigation_mode=investigation["investigation_mode"],
        investigation_model=investigation["investigation_model"],
        root_causes=investigation["root_causes"],
        recommendations=investigation["recommendations"],
        similar_incidents=recalled_memories,
        verification_status="pending",
        hindsight_document_id=doc_id,
        hindsight_synced=False,
    )
    db.add(incident)
    db.flush()

    for ev in bundle.evidence_events:
        db.add(
            LogEvidence(
                incident_id=incident.id,
                line_number=ev.line_number,
                timestamp=ev.timestamp,
                severity=ev.severity,
                service=ev.service,
                block_id=ev.block_id,
                template_id=ev.template_id,
                message=ev.message,
                is_anomaly_signal=ev.is_anomaly_signal,
                raw_line=ev.raw_line,
            )
        )
    db.commit()
    db.refresh(incident)

    # Retain concise incident summary (NOT full raw logs) into Hindsight
    top_cause = investigation["root_causes"][0]["cause"] if investigation["root_causes"] else "Under investigation"
    mem_summary = (
        f"Incident {incident.id}: {incident.title}\n"
        f"Service: {incident.service} | Severity: {incident.severity} | Label: {incident.predicted_label}\n"
        f"Source: {source_type} ({provenance})\n"
        f"Blocks: {', '.join(bundle.block_ids[:5]) if bundle.block_ids else 'N/A'}\n"
        f"Patterns: {', '.join(p['pattern'] for p in bundle.anomalous_patterns[:5])}\n"
        f"Summary: {incident.summary}\n"
        f"Hypothesis: {top_cause}"
    )
    mem_rec = memory.retain_memory(
        db,
        document_id=doc_id,
        title=incident.title,
        content=mem_summary,
        memory_type="incident_summary",
        source_type=source_type,
        provenance=provenance,
        incident_id=incident.id,
        tags=[incident.service, incident.severity, incident.predicted_label or "Unknown"],
        metadata={
            "service": incident.service,
            "severity": incident.severity,
            "predicted_label": incident.predicted_label or "",
            "original_label": incident.original_label or "",
        },
        context=f"Incident investigation ({incident.investigation_mode})",
    )
    incident.hindsight_synced = mem_rec.hindsight_status == "retained_hindsight"
    db.commit()
    db.refresh(incident)
    return incident


def apply_recommendation_feedback(
    db: Session,
    incident: Incident,
    *,
    step_id: str,
    decision: str,  # "approved" | "rejected" | "modified"
    developer_name: str,
    modified_action: Optional[str] = None,
    notes: str = "",
) -> Incident:
    """Step 7: Human approval / rejection / modification of recommended steps."""
    updated_recs: List[Dict[str, Any]] = []
    found = False
    for rec in incident.recommendations or []:
        item = dict(rec)
        if item.get("step_id") == step_id:
            found = True
            item["approval_status"] = decision
            if decision == "modified" and modified_action:
                item["modified_action"] = modified_action
            if notes:
                item["developer_notes"] = notes
        updated_recs.append(item)

    if not found:
        raise ValueError(f"Recommendation step '{step_id}' not found on incident {incident.id}")

    incident.recommendations = updated_recs
    if decision in {"approved", "modified"} and incident.status == "awaiting_approval":
        incident.status = "investigating"

    fb = FeedbackRecord(
        incident_id=incident.id,
        action_type=f"step_{decision}",
        step_id=step_id,
        decision=decision,
        developer_name=developer_name or "developer",
        notes=notes or (f"Modified to: {modified_action}" if modified_action else ""),
        outcome_success=None,
        hindsight_retained=False,
    )
    db.add(fb)
    db.commit()
    db.refresh(incident)
    return incident


def verify_incident_resolution(
    db: Session,
    incident: Incident,
    *,
    resolved: bool,
    developer_name: str,
    confirmed_root_cause: Optional[str] = None,
    resolution_summary: str = "",
    verification_logs: str = "",
) -> Incident:
    """Steps 8-10: Verify resolution with optional follow-up logs, record learning in Hindsight."""
    # If follow-up verification logs are provided, parse them to detect persistent anomalies
    verification_check_notes = ""
    effective_resolved = resolved
    if verification_logs.strip():
        check_bundle = process_logs(verification_logs, explicit_format=incident.log_format)
        if check_bundle.predicted_label == "Anomaly" and check_bundle.error_events > 0:
            verification_check_notes = (
                f" Follow-up verification logs still contain {check_bundle.error_events} anomalous signal(s) "
                f"(score={check_bundle.anomaly_score})."
            )
            if resolved:
                # Never mark verified_resolved without flagging persistent errors in verification logs
                effective_resolved = False
        else:
            verification_check_notes = (
                f" Follow-up verification logs parsed cleanly ({check_bundle.total_events} events, 0 error signals)."
            )

    # Update root causes if developer confirmed a specific cause
    if confirmed_root_cause:
        updated_causes = []
        matched = False
        for rc in incident.root_causes or []:
            item = dict(rc)
            if confirmed_root_cause.lower() in item.get("cause", "").lower():
                item["status"] = "confirmed" if effective_resolved else "possible"
                matched = True
            updated_causes.append(item)
        if not matched:
            updated_causes.insert(
                0,
                {
                    "cause": confirmed_root_cause,
                    "likelihood": "high",
                    "confidence": 0.95 if effective_resolved else 0.6,
                    "status": "confirmed" if effective_resolved else "possible",
                    "evidence_lines": [e.line_number for e in incident.evidence_lines[:3]],
                    "reasoning": "Confirmed by developer during resolution verification.",
                },
            )
        incident.root_causes = updated_causes

    if effective_resolved:
        incident.status = "resolved"
        incident.verification_status = "verified_resolved"
        incident.resolved_at = datetime.now(timezone.utc)
        incident.final_verified_resolution = (
            resolution_summary.strip()
            or "Verified resolved by developer after executing approved troubleshooting steps."
        )
    else:
        incident.status = "unresolved" if verification_check_notes else "investigating"
        incident.verification_status = "needs_further_action"

    incident.verification_notes = (resolution_summary + verification_check_notes).strip()

    # Record developer feedback & retain verified/failed attempt in Hindsight memory
    memory = get_memory_service()
    approved_actions = [
        r.get("modified_action") or r.get("action")
        for r in (incident.recommendations or [])
        if r.get("approval_status") in {"approved", "modified"}
    ]
    rejected_actions = [
        r.get("action")
        for r in (incident.recommendations or [])
        if r.get("approval_status") == "rejected"
    ]
    cause_text = confirmed_root_cause or (
        incident.root_causes[0]["cause"] if incident.root_causes else "Root cause pending"
    )

    mem_type = "verified_resolution" if effective_resolved else "failed_attempt"
    mem_doc_id = f"resolution-{incident.id}-{uuid.uuid4().hex[:6]}"
    mem_content = (
        f"Incident {incident.id} ({incident.title})\n"
        f"Service: {incident.service} | Outcome: {'VERIFIED RESOLVED' if effective_resolved else 'UNRESOLVED / ATTEMPT FAILED'}\n"
        f"Failure/Verification Reason: {incident.verification_notes}\n"
        f"Approved Actions Performed: {'; '.join(approved_actions) if approved_actions else 'None recorded'}\n"
        f"Rejected Actions: {'; '.join(rejected_actions) if rejected_actions else 'None'}\n"
        f"Root Cause: {cause_text}\n"
        f"Error Patterns: {', '.join(p['pattern'] for p in (incident.anomalous_patterns or [])[:5])}\n"
        f"Source: {incident.source_type} ({incident.provenance})\n"
        f"Resolution / Notes: {incident.verification_notes}"
    )
    extra_meta: Dict[str, Any] = {
        "incident_id": incident.id,
        "service": incident.service,
        "outcome_success": str(effective_resolved),
        "developer": developer_name,
        "approved_actions_json": json.dumps(approved_actions),
        "rejected_actions_json": json.dumps(rejected_actions),
    }
    if not effective_resolved:
        extra_meta["failed_actions_json"] = json.dumps(approved_actions)
        extra_meta["failure_reason"] = incident.verification_notes[:300]

    mem_rec = memory.retain_memory(
        db,
        document_id=mem_doc_id,
        title=f"{'Resolved' if effective_resolved else 'Attempt'}: {incident.title}",
        content=mem_content,
        memory_type=mem_type,
        source_type=incident.source_type,
        provenance=f"Developer verification by {developer_name} on {incident.id} ({incident.provenance})",
        incident_id=incident.id,
        tags=[
            incident.service,
            "verified" if effective_resolved else "unsuccessful_attempt",
            *[p["pattern"] for p in (incident.anomalous_patterns or [])[:3]],
        ],
        metadata=extra_meta,
        context=f"Resolution verification ({mem_type})",
    )

    fb = FeedbackRecord(
        incident_id=incident.id,
        action_type="verify_resolution" if effective_resolved else "reject_resolution",
        step_id=None,
        decision="verified_resolved" if effective_resolved else "needs_further_action",
        developer_name=developer_name or "developer",
        notes=incident.verification_notes,
        outcome_success=effective_resolved,
        verification_logs=verification_logs[:2000],
        hindsight_retained=True,
    )
    db.add(fb)
    incident.hindsight_synced = mem_rec.hindsight_status == "retained_hindsight" or incident.hindsight_synced
    db.commit()
    db.refresh(incident)
    return incident
