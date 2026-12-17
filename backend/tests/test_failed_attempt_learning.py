"""Tests verifying failed-attempt memory retrieval, Groq prompt injection, and recommendation adaptation."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault(
    "DATABASE_URL",
    f"sqlite:///{(BACKEND_DIR / 'tests' / 'test_incident_agent.db').as_posix()}",
)

from app.core.config import get_settings

get_settings.cache_clear()

from app.db.database import Base, SessionLocal, engine
from app.main import app
from app.services.groq_investigator import _extract_failed_attempts, investigate_incident
from app.services.kb_loader import seed_kb_into_memory
from app.services.log_processor import process_logs


@pytest.fixture(autouse=True)
def clean_db(monkeypatch):
    monkeypatch.setenv("HINDSIGHT_MODE", "fallback")
    monkeypatch.setenv("GROQ_API_KEY", "")
    get_settings.cache_clear()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_kb_into_memory(db)
    finally:
        db.close()
    yield
    Base.metadata.drop_all(bind=engine)


def test_failed_attempt_replaces_repeated_action_and_cites_incident_id_and_reason():
    """Reproduce INC-20261217-7A0A49 -> INC-20261217-D72D2F scenario in fallback & verify adaptation."""
    sample_log = (
        "081109 203615 148 INFO dfs.DataNode$DataXceiver: Receiving block blk_-1608999687919862906 src: /10.250.19.102:54106 dest: /10.250.19.102:50010\n"
        "081109 203645 148 WARN dfs.DataNode$PacketResponder: PacketResponder 1 for block blk_-1608999687919862906 Exception java.net.SocketTimeoutException: 60000 millis timeout\n"
        "081109 203645 148 ERROR dfs.DataNode$DataXceiver: writeBlock blk_-1608999687919862906 received exception java.io.IOException: Connection reset by peer"
    )

    with TestClient(app) as client:
        # 1. Create incident 1, approve the network connectivity/latency check, then mark unresolved (failed_attempt)
        r1 = client.post(
            "/api/incidents/ingest",
            json={
                "title": "DataNode writeBlock pipeline timeout (Attempt 1)",
                "description": "Write pipeline failed on rack 4",
                "raw_content": sample_log,
                "filename": "test.log",
            },
        )
        assert r1.status_code == 200
        inc1 = r1.json()
        # Find a network/latency or first step and approve it
        target_step = inc1["recommendations"][0]
        failed_action_text = target_step["action"]
        client.post(
            f"/api/incidents/{inc1['id']}/recommendations/{target_step['step_id']}/decision",
            json={"decision": "approved", "developer_name": "sre-engineer"},
        )
        v1 = client.post(
            f"/api/incidents/{inc1['id']}/verify",
            json={
                "resolved": False,
                "developer_name": "sre-engineer",
                "resolution_summary": "Checked network connectivity and latency between DataNodes; latency was normal and issue remained unresolved.",
            },
        )
        assert v1.status_code == 200
        assert v1.json()["verification_status"] == "needs_further_action"

        # 2. Add 4 more similar incidents so generic top-5 recall has competing incident_summary entries
        for idx in range(4):
            client.post(
                "/api/incidents/ingest",
                json={
                    "title": f"Competing HDFS Incident {idx}",
                    "description": "Another writeBlock timeout",
                    "raw_content": sample_log,
                },
            )

        # 3. Ingest new similar incident -> must still retrieve inc1's failed_attempt and adapt recommendations!
        r2 = client.post(
            "/api/incidents/ingest",
            json={
                "title": "New DataNode writeBlock pipeline timeout",
                "description": "Recurring pipeline stall on rack 4",
                "raw_content": sample_log,
                "filename": "test.log",
            },
        )
        assert r2.status_code == 200
        inc2 = r2.json()

        # Failed-attempt memory was explicitly retrieved
        failed_mems = [m for m in inc2["similar_incidents"] if m.get("memory_type") == "failed_attempt"]
        assert any(m.get("incident_id") == inc1["id"] for m in failed_mems)

        # Structured insights and summary include previous failed incident ID and reason
        assert inc1["id"] in inc2["summary"]
        assert "latency was normal and issue remained unresolved" in inc2["summary"]
        assert any(fa["failed_incident_id"] == inc1["id"] for fa in inc2["failed_attempt_insights"])

        # Recommendations did NOT blindly repeat the failed action
        rec_actions = [r["action"].lower() for r in inc2["recommendations"]]
        assert failed_action_text.lower() not in rec_actions
        assert all(r["approval_status"] == "pending" for r in inc2["recommendations"])


def test_groq_prompt_receives_failed_attempts_and_reconciles_blind_repeats(monkeypatch):
    """Verify Groq receives prior_failed_attempts and blind repeats are replaced while justified repeats are preserved."""
    captured_prompts = []

    class _FakeCompletions:
        def __init__(self, responses):
            self._responses = list(responses)

        def create(self, **kwargs):
            captured_prompts.append(kwargs["messages"])
            payload = self._responses.pop(0)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))]
            )

    class _FakeGroq:
        responses = []

        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=_FakeCompletions(self.responses))

    monkeypatch.setenv("GROQ_API_KEY", "test-fake-key")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    get_settings.cache_clear()
    monkeypatch.setitem(sys.modules, "groq", SimpleNamespace(Groq=_FakeGroq))

    bundle = process_logs(
        "081109 203645 148 ERROR dfs.DataNode$DataXceiver: writeBlock blk_111 received exception java.net.SocketTimeoutException",
        filename="test.log",
    )
    recalled = [
        {
            "document_id": "resolution-INC-20261217-7A0A49-abc",
            "incident_id": "INC-20261217-7A0A49",
            "title": "Attempt: dfs.DataNode$DataXceiver Anomaly Incident (LOG)",
            "memory_type": "failed_attempt",
            "source_type": "uploaded_log",
            "provenance": "Developer verification by sre-engineer on INC-20261217-7A0A49",
            "tags": ["unsuccessful_attempt"],
            "similarity_score": 0.91,
            "summary": (
                "Incident INC-20261217-7A0A49 (dfs.DataNode$DataXceiver Anomaly Incident)\n"
                "Service: dfs.DataNode$DataXceiver | Outcome: UNRESOLVED / ATTEMPT FAILED\n"
                "Approved Actions Performed: Validate network connectivity and latency between the involved DataNodes\n"
                "Rejected Actions: None\n"
                "Resolution / Notes: Demo test: Recommendation was approved, but the network connectivity check was not executed. Issue remains unresolved."
            ),
            "metadata": {},
        }
    ]

    # Case A: Groq blindly suggests the exact paraphrase "Collect network latency metrics between the affected DataNodes"
    _FakeGroq.responses = [
        {
            "summary": "Write pipeline socket timeout detected on blk_111.",
            "root_causes": [
                {
                    "cause": "DataNode pipeline stall",
                    "likelihood": "high",
                    "confidence": 0.78,
                    "status": "possible",
                    "evidence_lines": [1],
                    "reasoning": "SocketTimeoutException during writeBlock.",
                }
            ],
            "recommendations": [
                {
                    "step_order": 1,
                    "action": "Collect network latency metrics between the affected DataNodes",
                    "command_hint": "ping -c 5 <peer>",
                    "rationale": "Check network latency.",
                    "risk_level": "low",
                    "prerequisites": ["SSH access"],
                }
            ],
        }
    ]

    res_blind = investigate_incident(bundle=bundle, recalled_memories=recalled)
    assert res_blind["investigation_mode"] == "groq_llm"

    # Prompt explicitly included prior_failed_attempts
    user_payload = json.loads(captured_prompts[0][1]["content"].split("Investigate this incident:\n", 1)[1])
    assert len(user_payload["prior_failed_attempts"]) == 1
    assert user_payload["prior_failed_attempts"][0]["failed_incident_id"] == "INC-20261217-7A0A49"
    assert "Validate network connectivity and latency between the involved DataNodes" in user_payload["prior_failed_attempts"][0]["failed_actions"]

    # Blind repeat was caught and replaced with an alternative step referencing INC-20261217-7A0A49
    step0 = res_blind["recommendations"][0]
    assert step0["action"] != "Collect network latency metrics between the affected DataNodes"
    assert step0["replaces_failed_action"] == "Validate network connectivity and latency between the involved DataNodes"
    assert step0["prior_failed_incident_id"] == "INC-20261217-7A0A49"
    assert "not executed" in step0["prior_failed_reason"]
    assert "INC-20261217-7A0A49" in res_blind["summary"]

    # Case B: Groq explicitly justifies repeating the action with what is different this time
    _FakeGroq.responses = [
        {
            "summary": "Write pipeline socket timeout detected on blk_111.",
            "root_causes": [
                {
                    "cause": "DataNode pipeline stall",
                    "likelihood": "high",
                    "confidence": 0.78,
                    "status": "possible",
                    "evidence_lines": [1],
                    "reasoning": "SocketTimeoutException during writeBlock.",
                }
            ],
            "recommendations": [
                {
                    "step_order": 1,
                    "action": "Collect network latency metrics between the affected DataNodes",
                    "command_hint": "ss -ti && ping -c 20 <peer>",
                    "rationale": "Validate path loss across rack switches.",
                    "risk_level": "low",
                    "prerequisites": ["SSH access"],
                    "repeats_failed_action": True,
                    "prior_failed_incident_id": "INC-20261217-7A0A49",
                    "prior_failed_reason": "Network connectivity check was not executed previously.",
                    "repeat_justification": "In INC-20261217-7A0A49 the check was never actually run; this time capture TCP retransmits alongside RTT.",
                }
            ],
        }
    ]
    res_justified = investigate_incident(bundle=bundle, recalled_memories=recalled)
    j_step = res_justified["recommendations"][0]
    assert j_step["repeats_failed_action"] is True
    assert j_step["prior_failed_incident_id"] == "INC-20261217-7A0A49"
    assert "never actually run" in j_step["repeat_justification"]
    assert "Human approval required" in " ".join(j_step["prerequisites"])
