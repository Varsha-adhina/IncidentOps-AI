"""Regression tests ensuring unsupported operational actions are blocked in favor of read-only diagnostics."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault(
    "DATABASE_URL",
    f"sqlite:///{(BACKEND_DIR / 'tests' / 'test_incident_agent.db').as_posix()}",
)

from app.core.config import get_settings

get_settings.cache_clear()

from app.services.groq_investigator import _classify_operational_action, investigate_incident
from app.services.log_processor import process_logs


def test_unsupported_maintenance_decommission_and_restart_are_replaced_with_readonly_checks(monkeypatch):
    """Logs without dead-node / Connection refused evidence must not recommend maintenance mode or restarts."""
    class _FakeCompletions:
        def create(self, **kwargs):
            payload = {
                "summary": "Incomplete block sequence observed in DataNode INFO logs.",
                "root_causes": [
                    {
                        "cause": "Possible transient write pipeline stall",
                        "likelihood": "medium",
                        "confidence": 0.55,
                        "status": "possible",
                        "evidence_lines": [1],
                        "reasoning": "Only incomplete block sequence observed; no explicit node crash.",
                    }
                ],
                "recommendations": [
                    {
                        "step_order": 1,
                        "action": "Use HDFS maintenance mode or graceful decommissioning before restarting DataNodes",
                        "command_hint": "hdfs dfsadmin -refreshNodes",
                        "rationale": "Prepare DataNode for restart.",
                        "risk_level": "medium",
                        "prerequisites": ["Cluster admin access"],
                    },
                    {
                        "step_order": 2,
                        "action": "Schedule a rolling restart of affected DataNode daemons",
                        "command_hint": "systemctl restart hadoop-hdfs-datanode",
                        "rationale": "Restart daemon.",
                        "risk_level": "high",
                        "prerequisites": ["Admin access"],
                    },
                    {
                        "step_order": 3,
                        "action": "Inspect DataNode disk I/O wait, queue depth, and volume free space on affected hosts",
                        "command_hint": "iostat -xz 1 5 && df -h",
                        "rationale": "Check disk health.",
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

    # Log has only an incomplete block sequence (no Connection refused, no dead DataNode, no SafeMode)
    bundle = process_logs(
        "081109 203521 145 INFO dfs.DataNode$DataXceiver: Receiving block blk_-999999 src: /10.250.19.102:39325 dest: /10.250.19.102:50010",
        filename="test.log",
    )
    recalled = [
        {
            "document_id": "resolution-INC-20261217-7A0A49-abc",
            "incident_id": "INC-20261217-7A0A49",
            "title": "Attempt: DataNode Anomaly",
            "memory_type": "failed_attempt",
            "source_type": "uploaded_log",
            "provenance": "Developer verification",
            "tags": ["unsuccessful_attempt"],
            "similarity_score": 0.85,
            "summary": (
                "Incident INC-20261217-7A0A49\n"
                "Approved Actions Performed: Validate network connectivity and latency between the involved DataNodes\n"
                "Resolution / Notes: Network check did not resolve the incident."
            ),
            "metadata": {},
        }
    ]

    res = investigate_incident(bundle=bundle, recalled_memories=recalled)
    recs = res["recommendations"]

    # Ensure NO maintenance mode, decommissioning, or restart recommendations survived
    for r in recs:
        op = _classify_operational_action(r["action"], r.get("command_hint", ""), r.get("risk_level", "low"))
        assert op is None, f"Unexpected operational step slipped through: {r['action']}"
        assert r["risk_level"] == "low"
        assert r["approval_status"] == "pending"

    # Failed-attempt attribution and diversity still preserved
    assert "INC-20261217-7A0A49" in res["summary"]
    assert len(recs) >= 3


def test_supported_operational_action_allowed_with_human_approval_when_strong_evidence_exists(monkeypatch):
    """When logs explicitly show Connection refused on port 50010, gated maintenance/restart is permitted."""
    class _FakeCompletions:
        def create(self, **kwargs):
            payload = {
                "summary": "DataNode daemon unreachable on port 50010 (Connection refused).",
                "root_causes": [
                    {
                        "cause": "DataNode daemon down or stopped during transfer",
                        "likelihood": "high",
                        "confidence": 0.82,
                        "status": "possible",
                        "evidence_lines": [1, 2],
                        "reasoning": "ConnectException: Connection refused on port 50010.",
                    }
                ],
                "recommendations": [
                    {
                        "step_order": 1,
                        "action": "Confirm DataNode service health and active listening port 50010",
                        "command_hint": "systemctl status hadoop-hdfs-datanode && ss -tlnp | grep 50010",
                        "rationale": "Verify daemon state.",
                        "risk_level": "low",
                        "prerequisites": ["Host access"],
                    },
                    {
                        "step_order": 2,
                        "action": "Use HDFS maintenance mode or graceful decommissioning before restarting DataNodes",
                        "command_hint": "hdfs dfsadmin -refreshNodes",
                        "rationale": "Avoid breaking active pipelines during node recovery.",
                        "risk_level": "medium",
                        "prerequisites": ["Updated exclude/maintenance list"],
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
    get_settings.cache_clear()
    monkeypatch.setitem(sys.modules, "groq", SimpleNamespace(Groq=_FakeGroq))

    bundle = process_logs(
        "2026-12-17T10:00:01Z ERROR dfs.DataNode$DataXceiver: Failed to transfer blk_555: java.net.ConnectException: Connection refused on port 50010\n"
        "2026-12-17T10:00:02Z ERROR dfs.DataNode$DataXceiver: Connection refused on port 50010",
        filename="datanode_refused.log",
    )
    res = investigate_incident(bundle=bundle, recalled_memories=[])
    actions = [r["action"] for r in res["recommendations"]]
    assert any("maintenance mode" in a.lower() for a in actions)
    maint_step = [r for r in res["recommendations"] if "maintenance mode" in r["action"].lower()][0]
    assert maint_step["approval_status"] == "pending"
    assert "Human approval required" in " ".join(maint_step["prerequisites"])
