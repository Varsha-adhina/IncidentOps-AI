"""End-to-end backend tests covering ingestion, grouping, memory, RCA, feedback, and verification."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Use isolated test DB during automated tests
os.environ.setdefault(
    "DATABASE_URL",
    f"sqlite:///{(BACKEND_DIR / 'tests' / 'test_incident_agent.db').as_posix()}",
)

from app.core.config import get_settings

get_settings.cache_clear()

from app.db.database import Base, SessionLocal, engine
from app.main import app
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


def test_normal_vs_anomalous_log_identification_and_formats():
    normal_log = (
        "081109 203518 143 INFO dfs.DataNode$DataXceiver: Receiving block blk_-3544583377289625738 src: /10.250.10.6:40524 dest: /10.250.10.6:50010\n"
        "081109 203519 145 INFO dfs.DataNode$PacketResponder: PacketResponder 0 for block blk_-3544583377289625738 terminating\n"
        "081109 203519 145 INFO dfs.DataNode$DataXceiver: Received block blk_-3544583377289625738 of size 67108864 from /10.250.10.6"
    )
    normal_res = process_logs(normal_log, filename="normal.log")
    assert normal_res.predicted_label == "Normal"
    assert normal_res.error_events == 0
    assert "blk_-3544583377289625738" in normal_res.block_ids

    anom_log = (
        "081109 203615 148 INFO dfs.DataNode$DataXceiver: Receiving block blk_-1608999687919862906 src: /10.250.19.102:54106 dest: /10.250.19.102:50010\n"
        "081109 203645 148 WARN dfs.DataNode$PacketResponder: PacketResponder 1 for block blk_-1608999687919862906 Exception java.net.SocketTimeoutException: 60000 millis timeout\n"
        "081109 203645 148 ERROR dfs.DataNode$DataXceiver: writeBlock blk_-1608999687919862906 received exception java.io.IOException: Connection reset by peer"
    )
    anom_res = process_logs(anom_log, filename="anom.txt")
    assert anom_res.predicted_label == "Anomaly"
    assert anom_res.error_events >= 2
    assert anom_res.anomaly_score >= 0.55

    csv_logs = (
        "timestamp,level,service,message\n"
        "2026-12-16T10:00:00Z,INFO,auth-api,Token validated\n"
        "2026-12-16T10:00:05Z,ERROR,payment-api,HTTP 503 QueuePool limit exceeded\n"
    )
    csv_res = process_logs(csv_logs, filename="events.csv")
    assert csv_res.log_format == "csv"
    assert csv_res.predicted_label == "Anomaly"
    assert len(csv_res.grouped_incidents) == 2

    json_logs = '[{"timestamp": "2026-12-16T10:00:00Z", "severity": "ERROR", "service": "orders", "message": "ChecksumException on block blk_111"}]'
    json_res = process_logs(json_logs, filename="events.json")
    assert json_res.log_format == "json"
    assert json_res.predicted_label == "Anomaly"
    assert "blk_111" in json_res.block_ids


def test_full_pipeline_feedback_verification_and_repeat_memory():
    with TestClient(app) as client:
        # 1. Ingest initial incident
        resp = client.post(
            "/api/incidents/ingest",
            json={
                "title": "DataNode writeBlock SocketTimeout on Rack 4",
                "description": "Write pipeline failed during heavy batch job",
                "raw_content": (
                    "081109 203615 148 INFO dfs.DataNode$DataXceiver: Receiving block blk_-1608999687919862906 src: /10.250.19.102:54106 dest: /10.250.19.102:50010\n"
                    "081109 203645 148 WARN dfs.DataNode$PacketResponder: PacketResponder 1 for block blk_-1608999687919862906 Exception java.net.SocketTimeoutException: 60000 millis timeout\n"
                    "081109 203645 148 ERROR dfs.DataNode$DataXceiver: writeBlock blk_-1608999687919862906 received exception java.io.IOException: Connection reset by peer"
                ),
                "filename": "rack4.log",
            },
        )
        assert resp.status_code == 200
        inc1 = resp.json()
        assert inc1["predicted_label"] == "Anomaly"
        assert len(inc1["root_causes"]) >= 1
        assert len(inc1["root_causes"][0]["evidence_lines"]) >= 1
        assert len(inc1["recommendations"]) >= 1
        assert len(inc1["similar_incidents"]) >= 1

        # 2. Human approves and modifies recommendation step
        step_id = inc1["recommendations"][0]["step_id"]
        dec_resp = client.post(
            f"/api/incidents/{inc1['id']}/recommendations/{step_id}/decision",
            json={
                "decision": "modified",
                "developer_name": "alice",
                "modified_action": "Checked iostat -xz and cleared runaway compaction job saturating /data1",
                "notes": "Disk queue depth was 128 on DataNode 10.250.19.102",
            },
        )
        assert dec_resp.status_code == 200
        assert dec_resp.json()["recommendations"][0]["approval_status"] == "modified"

        # 3. Verify with bad logs -> system refuses to mark resolved!
        bad_verify = client.post(
            f"/api/incidents/{inc1['id']}/verify",
            json={
                "resolved": True,
                "developer_name": "alice",
                "confirmed_root_cause": "Disk I/O saturation on DataNode 10.250.19.102",
                "resolution_summary": "Attempted restart",
                "verification_logs": "081109 204000 148 ERROR dfs.DataNode$DataXceiver: writeBlock blk_999 received exception SocketTimeoutException",
            },
        )
        assert bad_verify.status_code == 200
        assert bad_verify.json()["verification_status"] == "needs_further_action"
        assert bad_verify.json()["status"] != "resolved"

        # 4. Verify with clean logs -> marks verified_resolved and stores in memory!
        good_verify = client.post(
            f"/api/incidents/{inc1['id']}/verify",
            json={
                "resolved": True,
                "developer_name": "alice",
                "confirmed_root_cause": "Disk I/O saturation on DataNode 10.250.19.102",
                "resolution_summary": "Throttled compaction I/O and drained saturated DataNode volume.",
                "verification_logs": (
                    "081109 205000 148 INFO dfs.DataNode$DataXceiver: Receiving block blk_999999 src: /10.250.19.102:50000 dest: /10.250.19.103:50010\n"
                    "081109 205001 148 INFO dfs.DataNode$PacketResponder: PacketResponder 0 for block blk_999999 terminating"
                ),
            },
        )
        assert good_verify.status_code == 200
        assert good_verify.json()["status"] == "resolved"
        assert good_verify.json()["verification_status"] == "verified_resolved"

        # 5. Repeated incident arrives -> retrieves the verified resolution from memory!
        resp2 = client.post(
            "/api/incidents/ingest",
            json={
                "title": "Another Rack 4 writeBlock SocketTimeout",
                "description": "Recurring replication timeout on DataNode",
                "raw_content": (
                    "081110 091000 220 WARN dfs.DataNode$PacketResponder: PacketResponder 1 for block blk_-777777 Exception java.net.SocketTimeoutException: 60000 millis timeout\n"
                    "081110 091001 220 ERROR dfs.DataNode$DataXceiver: writeBlock blk_-777777 received exception java.io.IOException: Connection reset by peer"
                ),
            },
        )
        assert resp2.status_code == 200
        inc2 = resp2.json()
        recalled_ids = [m.get("incident_id") for m in inc2["similar_incidents"]]
        recalled_types = [m.get("memory_type") for m in inc2["similar_incidents"]]
        assert inc1["id"] in recalled_ids
        assert "verified_resolution" in recalled_types

        # 6. Check evaluation endpoint runs cleanly
        eval_resp = client.post("/api/evaluation/run")
        assert eval_resp.status_code == 200
        metrics = eval_resp.json()["metrics"]
        assert metrics["root_cause_accuracy"]["accuracy"] >= 0.8
        assert metrics["recommendation_quality"]["pass_rate"] == 1.0
