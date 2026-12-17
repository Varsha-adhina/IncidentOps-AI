"""Pydantic request and response schemas for the Incident Response API."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class IngestIncidentRequest(BaseModel):
    title: Optional[str] = None
    description: str = ""
    raw_content: str = Field(..., min_length=1)
    filename: Optional[str] = None
    explicit_format: Optional[Literal["txt", "log", "csv", "json"]] = None
    service: Optional[str] = None
    source_type: str = "uploaded_log"
    provenance: str = "User submitted incident logs"


class StepDecisionRequest(BaseModel):
    decision: Literal["approved", "rejected", "modified"]
    developer_name: str = "developer"
    modified_action: Optional[str] = None
    notes: str = ""


class VerifyResolutionRequest(BaseModel):
    resolved: bool
    developer_name: str = "developer"
    confirmed_root_cause: Optional[str] = None
    resolution_summary: str = ""
    verification_logs: str = ""


class RecallQueryRequest(BaseModel):
    query: str = Field(..., min_length=2)
    limit: int = Field(default=5, ge=1, le=20)
    tags: Optional[List[str]] = None


class PreprocessHdfsRequest(BaseModel):
    max_blocks: Optional[int] = Field(default=None, ge=10, le=5000)
    anomaly_ratio: Optional[float] = Field(default=None, ge=0.05, le=0.95)
    max_raw_lines: Optional[int] = Field(default=None, ge=1000, le=2000000)


class ImportHdfsSamplesRequest(BaseModel):
    count: int = Field(default=4, ge=1, le=20)
    only_anomalies: bool = False


class LogEvidenceOut(BaseModel):
    id: int
    line_number: int
    timestamp: str
    severity: str
    service: str
    block_id: Optional[str]
    template_id: Optional[str]
    message: str
    is_anomaly_signal: bool
    raw_line: str

    model_config = {"from_attributes": True}


class FeedbackRecordOut(BaseModel):
    id: int
    incident_id: str
    action_type: str
    step_id: Optional[str]
    decision: str
    developer_name: str
    notes: str
    outcome_success: Optional[bool]
    verification_logs: str
    hindsight_retained: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class IncidentSummaryOut(BaseModel):
    id: str
    title: str
    service: str
    severity: str
    status: str
    source_type: str
    provenance: str
    dataset_origin: str
    original_label: Optional[str]
    predicted_label: Optional[str]
    anomaly_score: float
    log_format: str
    total_events: int
    error_events: int
    investigation_mode: str
    investigation_model: str
    verification_status: str
    hindsight_synced: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class IncidentDetailOut(IncidentSummaryOut):
    description: str
    block_ids: List[str]
    raw_file_name: Optional[str]
    anomalous_patterns: List[Dict[str, Any]]
    summary: str
    root_causes: List[Dict[str, Any]]
    recommendations: List[Dict[str, Any]]
    similar_incidents: List[Dict[str, Any]]
    failed_attempt_insights: List[Dict[str, Any]] = []
    verification_notes: str
    final_verified_resolution: str
    hindsight_document_id: Optional[str]
    resolved_at: Optional[datetime]
    evidence_lines: List[LogEvidenceOut] = []
    feedback_records: List[FeedbackRecordOut] = []
