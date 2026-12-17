"""Loads documented postmortems and clearly labelled synthetic KB entries into memory."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import MemoryRecord
from app.services.hindsight_memory import get_memory_service


def load_kb_entries() -> List[Dict[str, Any]]:
    kb_file = get_settings().knowledge_base_dir / "incidents_kb.json"
    if not kb_file.exists():
        return []
    return json.loads(kb_file.read_text(encoding="utf-8"))


def seed_kb_into_memory(db: Session, force: bool = False) -> int:
    """Seed documented postmortems and synthetic test scenarios into Hindsight memory."""
    entries = load_kb_entries()
    memory = get_memory_service()
    health = memory.check_health()
    count = 0
    for entry in entries:
        doc_id = f"kb-{entry['kb_id']}"
        existing = db.query(MemoryRecord).filter(MemoryRecord.document_id == doc_id).first()
        if not force and existing is not None:
            if existing.hindsight_status == "retained_hindsight" or not health["connected"]:
                continue

        steps_text = "; ".join(
            f"Step {s['step_order']}: {s['action']} (Risk: {s['risk_level']})"
            for s in entry.get("recommended_steps", [])
        )
        content = (
            f"Title: {entry['title']}\n"
            f"Service: {entry['service']} | Severity: {entry['severity']}\n"
            f"Source Type: {entry['source_type']} | Provenance: {entry['provenance']}\n"
            f"Symptoms: {'; '.join(entry.get('symptoms', []))}\n"
            f"Root Cause: {entry['root_cause']}\n"
            f"Recommended Steps: {steps_text}\n"
            f"Verification Criteria: {'; '.join(entry.get('verification_criteria', []))}"
        )
        memory.retain_memory(
            db,
            document_id=doc_id,
            title=entry["title"],
            content=content,
            memory_type="knowledge_base",
            source_type=entry["source_type"],
            provenance=entry["provenance"],
            tags=[entry["service"], entry["severity"], entry["dataset_origin"]],
            metadata={
                "kb_id": entry["kb_id"],
                "service": entry["service"],
                "severity": entry["severity"],
                "root_cause": entry["root_cause"],
                "recommended_steps_json": json.dumps(entry.get("recommended_steps", [])),
                "verification_criteria_json": json.dumps(entry.get("verification_criteria", [])),
            },
            context=f"Knowledge Base Entry ({entry['source_type']})",
        )
        count += 1
    return count


def match_kb_entries(log_text: str, service: str = "") -> List[Dict[str, Any]]:
    """Deterministic pattern matching against KB entries for grounded fallback & augmentation."""
    entries = load_kb_entries()
    matches: List[Tuple[float, Dict[str, Any]]] = []
    for entry in entries:
        score = 0.0
        for pat in entry.get("log_patterns", []):
            try:
                if re.search(pat, log_text, re.IGNORECASE):
                    score += 0.28
            except re.error:
                if pat.lower() in log_text.lower():
                    score += 0.25
        if service and entry.get("service", "").lower() in service.lower():
            score += 0.15
        if score > 0:
            matches.append((min(0.95, score), entry))
    matches.sort(key=lambda x: x[0], reverse=True)
    return [{**entry, "pattern_score": round(score, 3)} for score, entry in matches]
