"""REST API routes for incident ingestion, investigation, Hindsight memory, feedback, and evaluation."""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.database import get_db
from app.db.models import EvaluationRun, Incident, MemoryRecord
from app.schemas import (
    ImportHdfsSamplesRequest,
    IncidentDetailOut,
    IncidentSummaryOut,
    IngestIncidentRequest,
    PreprocessHdfsRequest,
    RecallQueryRequest,
    StepDecisionRequest,
    VerifyResolutionRequest,
)
from app.services.embeddings import get_embedding_service
from app.services.evaluation import run_full_evaluation
from app.services.hdfs_dataset import (
    get_hdfs_dataset_status,
    load_processed_hdfs_subset,
    preprocess_hdfs_subset,
)
from app.services.hindsight_memory import get_memory_service
from app.services.incident_pipeline import (
    apply_recommendation_feedback,
    create_and_investigate_incident,
    verify_incident_resolution,
)
from app.services.kb_loader import seed_kb_into_memory

router = APIRouter(prefix="/api")


@router.get("/health")
def health_check(db: Session = Depends(get_db)) -> Dict[str, Any]:
    settings = get_settings()
    memory = get_memory_service()
    hindsight_status = memory.check_health(force=True)
    embedder = get_embedding_service()
    incident_count = db.query(Incident).count()
    memory_count = db.query(MemoryRecord).count()
    return {
        "status": "ok",
        "app_name": settings.app_name,
        "database_url_type": "sqlite" if settings.database_url.startswith("sqlite") else "postgresql",
        "groq_configured": bool(settings.groq_api_key and settings.groq_api_key.strip()),
        "groq_model": settings.groq_model,
        "hindsight": hindsight_status,
        "embedding_backend": embedder.backend_name,
        "hdfs_dataset": get_hdfs_dataset_status(),
        "counts": {
            "incidents": incident_count,
            "memories": memory_count,
        },
    }


@router.get("/dashboard/metrics")
def dashboard_metrics(db: Session = Depends(get_db)) -> Dict[str, Any]:
    incidents = db.query(Incident).order_by(Incident.created_at.desc()).all()
    total = len(incidents)
    resolved = sum(1 for i in incidents if i.status == "resolved")
    active = total - resolved
    awaiting_approval = sum(1 for i in incidents if i.status == "awaiting_approval")

    severity_counts = Counter(i.severity for i in incidents)
    status_counts = Counter(i.status for i in incidents)
    source_counts = Counter(i.source_type for i in incidents)
    mode_counts = Counter(i.investigation_mode for i in incidents)

    latest_eval = db.query(EvaluationRun).order_by(EvaluationRun.created_at.desc()).first()
    memory_count = db.query(MemoryRecord).count()
    verified_memories = db.query(MemoryRecord).filter(MemoryRecord.memory_type == "verified_resolution").count()

    return {
        "totals": {
            "total_incidents": total,
            "active_incidents": active,
            "resolved_incidents": resolved,
            "awaiting_approval": awaiting_approval,
            "memory_records": memory_count,
            "verified_resolutions": verified_memories,
        },
        "severity_distribution": [
            {"name": sev, "value": severity_counts.get(sev, 0)}
            for sev in ["critical", "high", "medium", "low"]
        ],
        "status_distribution": [{"name": k, "value": v} for k, v in status_counts.items()],
        "source_distribution": [{"name": k, "value": v} for k, v in source_counts.items()],
        "investigation_modes": [{"name": k, "value": v} for k, v in mode_counts.items()],
        "recent_incidents": [IncidentSummaryOut.model_validate(i).model_dump() for i in incidents[:8]],
        "latest_evaluation": (
            {
                "id": latest_eval.id,
                "run_name": latest_eval.run_name,
                "dataset_name": latest_eval.dataset_name,
                "sample_count": latest_eval.sample_count,
                "metrics": latest_eval.metrics_json,
                "created_at": latest_eval.created_at.isoformat(),
            }
            if latest_eval
            else None
        ),
    }


@router.get("/incidents", response_model=List[IncidentSummaryOut])
def list_incidents(
    status: Optional[str] = None,
    severity: Optional[str] = None,
    source_type: Optional[str] = None,
    db: Session = Depends(get_db),
) -> List[Incident]:
    query = db.query(Incident)
    if status:
        query = query.filter(Incident.status == status)
    if severity:
        query = query.filter(Incident.severity == severity)
    if source_type:
        query = query.filter(Incident.source_type == source_type)
    return query.order_by(Incident.created_at.desc()).all()


@router.get("/incidents/{incident_id}", response_model=IncidentDetailOut)
def get_incident(incident_id: str, db: Session = Depends(get_db)) -> Incident:
    incident = db.query(Incident).filter(Incident.id == incident_id).first()
    if not incident:
        raise HTTPException(status_code=404, detail=f"Incident {incident_id} not found")
    return incident


@router.post("/incidents/ingest", response_model=IncidentDetailOut)
def ingest_incident_json(payload: IngestIncidentRequest, db: Session = Depends(get_db)) -> Incident:
    return create_and_investigate_incident(
        db,
        title=payload.title,
        description=payload.description,
        raw_content=payload.raw_content,
        filename=payload.filename,
        explicit_format=payload.explicit_format,
        service_override=payload.service,
        source_type=payload.source_type,
        provenance=payload.provenance,
        dataset_origin="user_upload" if payload.source_type == "uploaded_log" else payload.source_type,
    )


@router.post("/incidents/upload", response_model=IncidentDetailOut)
async def upload_incident_file(
    file: UploadFile = File(...),
    title: Optional[str] = Form(default=None),
    description: str = Form(default=""),
    service: Optional[str] = Form(default=None),
    db: Session = Depends(get_db),
) -> Incident:
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    try:
        text_content = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        text_content = raw_bytes.decode("latin-1", errors="replace")

    return create_and_investigate_incident(
        db,
        title=title,
        description=description,
        raw_content=text_content,
        filename=file.filename,
        service_override=service,
        source_type="uploaded_log",
        provenance=f"Uploaded file: {file.filename}",
        dataset_origin="user_upload",
    )


@router.post("/incidents/{incident_id}/recommendations/{step_id}/decision", response_model=IncidentDetailOut)
def decide_recommendation(
    incident_id: str,
    step_id: str,
    payload: StepDecisionRequest,
    db: Session = Depends(get_db),
) -> Incident:
    incident = db.query(Incident).filter(Incident.id == incident_id).first()
    if not incident:
        raise HTTPException(status_code=404, detail=f"Incident {incident_id} not found")
    try:
        return apply_recommendation_feedback(
            db,
            incident,
            step_id=step_id,
            decision=payload.decision,
            developer_name=payload.developer_name,
            modified_action=payload.modified_action,
            notes=payload.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/incidents/{incident_id}/verify", response_model=IncidentDetailOut)
def verify_resolution(
    incident_id: str,
    payload: VerifyResolutionRequest,
    db: Session = Depends(get_db),
) -> Incident:
    incident = db.query(Incident).filter(Incident.id == incident_id).first()
    if not incident:
        raise HTTPException(status_code=404, detail=f"Incident {incident_id} not found")
    return verify_incident_resolution(
        db,
        incident,
        resolved=payload.resolved,
        developer_name=payload.developer_name,
        confirmed_root_cause=payload.confirmed_root_cause,
        resolution_summary=payload.resolution_summary,
        verification_logs=payload.verification_logs,
    )


@router.get("/memory")
def list_memories(memory_type: Optional[str] = None, db: Session = Depends(get_db)) -> Dict[str, Any]:
    memory = get_memory_service()
    health = memory.check_health()
    query = db.query(MemoryRecord)
    if memory_type:
        query = query.filter(MemoryRecord.memory_type == memory_type)
    records = query.order_by(MemoryRecord.created_at.desc()).all()
    return {
        "hindsight": health,
        "total": len(records),
        "records": [
            {
                "id": r.id,
                "bank_id": r.bank_id,
                "document_id": r.document_id,
                "incident_id": r.incident_id,
                "memory_type": r.memory_type,
                "source_type": r.source_type,
                "provenance": r.provenance,
                "title": r.title,
                "content": r.content,
                "tags": r.tags,
                "metadata": r.metadata_json,
                "hindsight_status": r.hindsight_status,
                "created_at": r.created_at.isoformat(),
            }
            for r in records
        ],
    }


@router.post("/memory/recall")
def recall_memories(payload: RecallQueryRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    memory = get_memory_service()
    return memory.recall_similar(db, query=payload.query, limit=payload.limit, tags=payload.tags)


@router.post("/memory/seed-kb")
def seed_kb(db: Session = Depends(get_db)) -> Dict[str, Any]:
    seeded = seed_kb_into_memory(db)
    return {"seeded_entries": seeded}


@router.get("/dataset/hdfs/status")
def hdfs_status() -> Dict[str, Any]:
    status = get_hdfs_dataset_status()
    if status["processed_available"]:
        try:
            subset = load_processed_hdfs_subset()
            status["subset_summary"] = {
                "selected_blocks": subset.get("selected_blocks"),
                "anomaly_blocks": subset.get("anomaly_blocks"),
                "normal_blocks": subset.get("normal_blocks"),
                "total_lines_scanned": subset.get("total_lines_scanned"),
                "template_count": subset.get("template_count"),
            }
        except Exception:
            pass
    return status


@router.post("/dataset/hdfs/preprocess")
def hdfs_preprocess(payload: PreprocessHdfsRequest) -> Dict[str, Any]:
    try:
        return preprocess_hdfs_subset(
            max_blocks=payload.max_blocks,
            anomaly_ratio=payload.anomaly_ratio,
            max_raw_lines=payload.max_raw_lines,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/dataset/hdfs/import-samples")
def hdfs_import_samples(payload: ImportHdfsSamplesRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    try:
        subset = load_processed_hdfs_subset()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    records = subset.get("records", [])
    if payload.only_anomalies:
        records = [r for r in records if r.get("original_label") == "Anomaly"]

    imported: List[Dict[str, Any]] = []
    # Pick diverse blocks not yet imported
    existing_titles = {i.title for i in db.query(Incident).all()}
    for rec in records:
        if len(imported) >= payload.count:
            break
        candidate_title = f"HDFS Block {rec['block_id']} ({rec['original_label']})"
        if candidate_title in existing_titles:
            continue
        inc = create_and_investigate_incident(
            db,
            title=candidate_title,
            description=f"Imported real LogHub HDFS_v1 block trace ({rec['line_count']} log lines, original dataset label: {rec['original_label']}).",
            raw_content=rec["raw_log"],
            filename=f"{rec['block_id']}.log",
            explicit_format="log",
            source_type="loghub_hdfs_v1",
            provenance=rec["provenance"],
            dataset_origin="HDFS_v1",
            original_label=rec["original_label"],
        )
        imported.append({"id": inc.id, "title": inc.title, "original_label": inc.original_label, "predicted_label": inc.predicted_label})

    return {"imported_count": len(imported), "incidents": imported}


@router.get("/evaluation/runs")
def list_evaluation_runs(db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    runs = db.query(EvaluationRun).order_by(EvaluationRun.created_at.desc()).all()
    return [
        {
            "id": r.id,
            "run_name": r.run_name,
            "dataset_name": r.dataset_name,
            "sample_count": r.sample_count,
            "metrics": r.metrics_json,
            "created_at": r.created_at.isoformat(),
        }
        for r in runs
    ]


@router.post("/evaluation/run")
def execute_evaluation(db: Session = Depends(get_db)) -> Dict[str, Any]:
    return run_full_evaluation(db)
