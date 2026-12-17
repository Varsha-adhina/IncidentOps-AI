"""Tests verifying intra-incident duplicate recommendation filtering and evidence-driven step diversity."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault(
    "DATABASE_URL",
    f"sqlite:///{(BACKEND_DIR / 'tests' / 'test_incident_agent.db').as_posix()}",
)

from app.core.config import get_settings

get_settings.cache_clear()

from app.services.groq_investigator import (
    _classify_diagnostic_category,
    _deduplicate_recommendations,
    investigate_incident,
)
from app.services.log_processor import process_logs


def test_duplicate_disk_io_recommendations_are_filtered_and_diversified(monkeypatch):
    """Verify Step 1 and Step 2 both checking disk I/O are collapsed to one, and diverse steps are selected."""
    class _FakeCompletions:
        def create(self, **kwargs):
            payload = {
                "summary": "HDFS DataNode writeBlock SocketTimeoutException observed on blk_101.",
                "root_causes": [
                    {
                        "cause": "Downstream DataNode disk or network stall during replication",
                        "likelihood": "high",
                        "confidence": 0.78,
                        "status": "possible",
                        "evidence_lines": [1, 2],
                        "reasoning": "SocketTimeoutException and Connection reset by peer on writeBlock.",
                    }
                ],
                "recommendations": [
                    {
                        "step_order": 1,
                        "action": "Inspect DataNode disk I/O latency and available disk space on affected hosts",
                        "command_hint": "iostat -xz 1 5 && df -h",
                        "rationale": "Disk I/O stalls block PacketResponder flushes.",
                        "risk_level": "low",
                        "prerequisites": ["SSH access"],
                    },
                    {
                        "step_order": 2,
                        "action": "Monitor disk I/O wait and queue depth on DataNodes",
                        "command_hint": "iostat -xz 5 3",
                        "rationale": "Checks whether disk saturation caused slow writes.",
                        "risk_level": "low",
                        "prerequisites": ["SSH access"],
                    },
                ],
            }
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))]
            )

    class _FakeGroq:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=_FakeCompletions())

    monkeypatch.setenv("GROQ_API_KEY", "test-fake-key")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    get_settings.cache_clear()
    monkeypatch.setitem(sys.modules, "groq", SimpleNamespace(Groq=_FakeGroq))

    bundle = process_logs(
        "081109 203645 148 WARN dfs.DataNode$PacketResponder: PacketResponder 1 for block blk_101 Exception java.net.SocketTimeoutException\n"
        "081109 203645 148 ERROR dfs.DataNode$DataXceiver: writeBlock blk_101 received exception java.io.IOException: Connection reset by peer",
        filename="test.log",
    )

    res = investigate_incident(bundle=bundle, recalled_memories=[])
    recs = res["recommendations"]
    categories = [_classify_diagnostic_category(r["action"], r.get("command_hint", "")) for r in recs]

    # Only ONE disk_io step should remain
    assert categories.count("disk_io") == 1
    # Should have diverse, non-overlapping steps covering other evidence-relevant layers
    assert len(recs) >= 3
    assert len(set(categories)) == len(categories)
    assert [r["step_order"] for r in recs] == list(range(1, len(recs) + 1))


def test_evidence_driven_selection_does_not_inject_irrelevant_hdfs_or_normal_steps(monkeypatch):
    """Non-HDFS services should not receive HDFS steps, and Normal traces should stay minimal."""
    monkeypatch.setenv("GROQ_API_KEY", "")
    get_settings.cache_clear()

    api_bundle = process_logs(
        '{"timestamp": "2026-12-17T10:00:00Z", "level": "ERROR", "service": "payment-api", "message": "HTTP 503 QueuePool limit reached, deadlock on orders table"}',
        filename="api.json",
    )
    api_res = investigate_incident(bundle=api_bundle, recalled_memories=[])
    api_text = " ".join(r["action"].lower() for r in api_res["recommendations"])
    assert "datanode" not in api_text
    assert "hdfs" not in api_text
    assert len(api_res["recommendations"]) >= 2

    normal_bundle = process_logs(
        "081109 203518 143 INFO dfs.DataNode$DataXceiver: Receiving block blk_202 src: /10.0.0.1:5000 dest: /10.0.0.2:50010\n"
        "081109 203519 145 INFO dfs.DataNode$PacketResponder: PacketResponder 0 for block blk_202 terminating\n"
        "081109 203519 145 INFO dfs.DataNode$DataXceiver: Received block blk_202 of size 67108864 from /10.0.0.1",
        filename="normal.log",
    )
    normal_res = investigate_incident(bundle=normal_bundle, recalled_memories=[])
    assert len(normal_res["recommendations"]) == 1
    assert "no remediation required" in normal_res["recommendations"][0]["action"].lower()


def test_deduplicate_recommendations_preserves_failed_attempt_metadata():
    """When two steps overlap and one carries failed-attempt metadata, keep the attributed step."""
    recs = [
        {
            "step_id": "STEP-1",
            "step_order": 1,
            "action": "Check DataNode disk I/O utilization",
            "command_hint": "",
            "rationale": "Disk check",
            "risk_level": "low",
            "prerequisites": [],
            "approval_status": "pending",
        },
        {
            "step_id": "STEP-2",
            "step_order": 2,
            "action": "Inspect DataNode disk I/O wait and volume free space",
            "command_hint": "iostat -xz 1 5 && df -h",
            "rationale": "Replaced failed network check",
            "risk_level": "low",
            "prerequisites": [],
            "approval_status": "pending",
            "replaces_failed_action": "Validate network connectivity",
            "prior_failed_incident_id": "INC-20261217-7A0A49",
            "prior_failed_reason": "Network check did not resolve issue",
        },
    ]
    deduped = _deduplicate_recommendations(recs)
    assert len(deduped) == 1
    assert deduped[0]["step_id"] == "STEP-2"
    assert deduped[0]["prior_failed_incident_id"] == "INC-20261217-7A0A49"
