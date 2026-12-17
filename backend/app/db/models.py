"""SQLAlchemy ORM models for incidents, log evidence, feedback, memory audit, and evaluations."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    service: Mapped[str] = mapped_column(String(120), default="unknown")
    severity: Mapped[str] = mapped_column(String(32), default="medium")
    status: Mapped[str] = mapped_column(String(32), default="investigating")

    # Provenance & dataset integrity
    source_type: Mapped[str] = mapped_column(String(64), default="uploaded_log")
    provenance: Mapped[str] = mapped_column(String(512), default="User uploaded incident logs")
    dataset_origin: Mapped[str] = mapped_column(String(120), default="user_upload")
    original_label: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    predicted_label: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    anomaly_score: Mapped[float] = mapped_column(Float, default=0.0)

    # Ingestion & grouping metadata
    block_ids: Mapped[List[str]] = mapped_column(JSON, default=list)
    raw_file_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    log_format: Mapped[str] = mapped_column(String(16), default="log")
    total_events: Mapped[int] = mapped_column(Integer, default=0)
    error_events: Mapped[int] = mapped_column(Integer, default=0)
    anomalous_patterns: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, default=list)

    # Investigation results
    summary: Mapped[str] = mapped_column(Text, default="")
    investigation_mode: Mapped[str] = mapped_column(String(64), default="pending")
    investigation_model: Mapped[str] = mapped_column(String(128), default="")
    root_causes: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, default=list)
    recommendations: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, default=list)
    similar_incidents: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, default=list)

    # Resolution & verification
    verification_status: Mapped[str] = mapped_column(String(32), default="pending")
    verification_notes: Mapped[str] = mapped_column(Text, default="")
    final_verified_resolution: Mapped[str] = mapped_column(Text, default="")

    # Hindsight memory sync
    hindsight_document_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    hindsight_synced: Mapped[bool] = mapped_column(Boolean, default=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    evidence_lines: Mapped[List["LogEvidence"]] = relationship(
        back_populates="incident", cascade="all, delete-orphan"
    )
    feedback_records: Mapped[List["FeedbackRecord"]] = relationship(
        back_populates="incident", cascade="all, delete-orphan"
    )

    @property
    def failed_attempt_insights(self) -> List[Dict[str, Any]]:
        from app.services.groq_investigator import _extract_failed_attempts

        return _extract_failed_attempts(self.similar_incidents or [])


class LogEvidence(Base):
    __tablename__ = "log_evidence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incident_id: Mapped[str] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"), index=True)
    line_number: Mapped[int] = mapped_column(Integer)
    timestamp: Mapped[str] = mapped_column(String(64), default="")
    severity: Mapped[str] = mapped_column(String(32), default="INFO")
    service: Mapped[str] = mapped_column(String(120), default="unknown")
    block_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    template_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    message: Mapped[str] = mapped_column(Text, default="")
    is_anomaly_signal: Mapped[bool] = mapped_column(Boolean, default=False)
    raw_line: Mapped[str] = mapped_column(Text, default="")

    incident: Mapped["Incident"] = relationship(back_populates="evidence_lines")


class FeedbackRecord(Base):
    __tablename__ = "feedback_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incident_id: Mapped[str] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"), index=True)
    action_type: Mapped[str] = mapped_column(String(64))
    step_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    decision: Mapped[str] = mapped_column(String(64))
    developer_name: Mapped[str] = mapped_column(String(120), default="developer")
    notes: Mapped[str] = mapped_column(Text, default="")
    outcome_success: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    verification_logs: Mapped[str] = mapped_column(Text, default="")
    hindsight_retained: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    incident: Mapped["Incident"] = relationship(back_populates="feedback_records")


class MemoryRecord(Base):
    __tablename__ = "memory_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    bank_id: Mapped[str] = mapped_column(String(128), index=True)
    document_id: Mapped[str] = mapped_column(String(128), index=True)
    incident_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    memory_type: Mapped[str] = mapped_column(String(64), default="incident_summary")
    source_type: Mapped[str] = mapped_column(String(64), default="uploaded_log")
    provenance: Mapped[str] = mapped_column(String(512), default="")
    title: Mapped[str] = mapped_column(String(255), default="")
    content: Mapped[str] = mapped_column(Text)
    tags: Mapped[List[str]] = mapped_column(JSON, default=list)
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict)
    embedding_json: Mapped[List[float]] = mapped_column(JSON, default=list)
    hindsight_status: Mapped[str] = mapped_column(String(64), default="retained_local_fallback")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EvaluationRun(Base):
    __tablename__ = "evaluation_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_name: Mapped[str] = mapped_column(String(128))
    dataset_name: Mapped[str] = mapped_column(String(128), default="LogHub HDFS_v1")
    sample_count: Mapped[int] = mapped_column(Integer, default=0)
    metrics_json: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
