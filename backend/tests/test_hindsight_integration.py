"""Tests for Hindsight async/sync loop isolation, thread-safety, and live server integration."""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import httpx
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
from app.services.hindsight_memory import HindsightMemoryService


def _live_hindsight_available() -> bool:
    try:
        r = httpx.get("http://127.0.0.1:8888/health", timeout=1.5)
        return r.status_code == 200
    except Exception:
        return False


class _LoopCheckingFakeClient:
    """Mock Hindsight client asserting all async calls execute inside a Task on ONE fixed loop."""

    def __init__(self) -> None:
        self.expected_loop: asyncio.AbstractEventLoop | None = None
        self.calls: list[str] = []

    def _assert_same_loop_in_task(self, op: str) -> None:
        loop = asyncio.get_running_loop()
        task = asyncio.current_task(loop=loop)
        if task is None:
            raise RuntimeError("Timeout context manager should be used inside a task")
        if self.expected_loop is None:
            self.expected_loop = loop
        elif loop is not self.expected_loop:
            raise RuntimeError("Timeout context manager should be used inside a task (loop mismatch)")
        self.calls.append(op)

    async def aget_version(self):
        self._assert_same_loop_in_task("aget_version")
        return SimpleNamespace(api_version="1.3.2-mock")

    async def acreate_bank(self, **kwargs):
        self._assert_same_loop_in_task("acreate_bank")
        return SimpleNamespace(bank_id=kwargs["bank_id"])

    async def aretain(self, **kwargs):
        self._assert_same_loop_in_task("aretain")
        return SimpleNamespace(success=True, bank_id=kwargs["bank_id"], items_count=1)

    async def arecall(self, **kwargs):
        self._assert_same_loop_in_task("arecall")
        return SimpleNamespace(
            results=[
                SimpleNamespace(
                    id="mem-1",
                    document_id="doc-mock-1",
                    text="SocketTimeoutException fixed by throttling compaction",
                    type="experience",
                    context="incident_resolution",
                    metadata={"incident_id": "INC-MOCK-1", "title": "Mock Historical Incident", "memory_type": "verified_resolution"},
                    tags=["hdfs"],
                    scores=SimpleNamespace(combined=0.91),
                )
            ]
        )

    async def areflect(self, **kwargs):
        self._assert_same_loop_in_task("areflect")
        return SimpleNamespace(text="Historical evidence points to disk compaction I/O saturation.")

    async def aclose(self):
        self._assert_same_loop_in_task("aclose")


def test_hindsight_service_single_loop_across_threads_and_async_context(monkeypatch):
    """Verify Hindsight async client never hits cross-loop/task RuntimeErrors under concurrency."""
    monkeypatch.setenv("HINDSIGHT_MODE", "auto")
    monkeypatch.setenv("HINDSIGHT_BASE_URL", "http://127.0.0.1:8888")
    get_settings.cache_clear()

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    fake_client = _LoopCheckingFakeClient()
    svc = HindsightMemoryService()
    svc._client = fake_client
    svc._client_key = ("http://127.0.0.1:8888", "")
    monkeypatch.setattr(svc, "_get_client", lambda: fake_client)
    monkeypatch.setattr(
        "app.services.hindsight_memory.httpx.get",
        lambda url, timeout=1.5: SimpleNamespace(raise_for_status=lambda: None),
    )

    try:
        # 1. Simulate FastAPI async lifespan calling health/retain while an event loop is already running
        async def inside_running_loop():
            h = await svc.acheck_health(force=True)
            assert h["connected"] is True
            assert h["mode"] == "hindsight_remote"
            assert h["version"] == "1.3.2-mock"

        asyncio.run(inside_running_loop())

        # 2. Simulate multiple AnyIO worker threads hitting the singleton concurrently
        def worker(idx: int):
            db = SessionLocal()
            try:
                h = svc.check_health(force=(idx == 0))
                assert h["connected"] is True
                rec = svc.retain_memory(
                    db,
                    document_id=f"unit-doc-{idx}",
                    title=f"Unit Incident {idx}",
                    content="DataNode SocketTimeoutException during writeBlock",
                    memory_type="incident_summary",
                    source_type="synthetic",
                    provenance="Unit concurrency test",
                )
                assert rec.hindsight_status == "retained_hindsight"
                recalled = svc.recall_similar(db, query="SocketTimeoutException writeBlock", limit=3)
                assert recalled["hindsight_connected"] is True
                assert recalled["retrieval_source"] == "hindsight_tempr"
                ref = svc.reflect_on_incident("SocketTimeoutException")
                assert ref and "compaction" in ref
            finally:
                db.close()

        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(worker, i) for i in range(4)]
            for fut in futures:
                fut.result()

        assert "aget_version" in fake_client.calls
        assert "acreate_bank" in fake_client.calls
        assert "aretain" in fake_client.calls
        assert "arecall" in fake_client.calls
        assert "areflect" in fake_client.calls
    finally:
        svc.close()
        assert "aclose" in fake_client.calls
        Base.metadata.drop_all(bind=engine)


@pytest.mark.skipif(not _live_hindsight_available(), reason="Live Hindsight server not reachable at http://127.0.0.1:8888")
def test_live_hindsight_server_connection_and_memory_operations(monkeypatch):
    """Verify real Hindsight 1.3.2 server bank creation, retain, recall, and FastAPI /api/health."""
    monkeypatch.setenv("HINDSIGHT_MODE", "auto")
    monkeypatch.setenv("HINDSIGHT_BASE_URL", "http://127.0.0.1:8888")
    monkeypatch.setenv("HINDSIGHT_BANK_ID", f"incident-test-{uuid.uuid4().hex[:8]}")
    get_settings.cache_clear()

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

    svc = HindsightMemoryService()
    db = SessionLocal()
    try:
        health = svc.check_health(force=True)
        assert health["connected"] is True
        assert health["mode"] == "hindsight_remote"
        assert health["error"] is None
        assert health["version"] is not None

        doc_id = f"live-doc-{uuid.uuid4().hex[:8]}"
        rec = svc.retain_memory(
            db,
            document_id=doc_id,
            title="Live Hindsight Integration Test Incident",
            content="HDFS writeBlock SocketTimeoutException resolved after reducing DataNode disk I/O contention.",
            memory_type="verified_resolution",
            source_type="synthetic",
            provenance="Automated live Hindsight integration test",
            tags=["hdfs", "live-test"],
        )
        assert rec.hindsight_status == "retained_hindsight"

        recall = svc.recall_similar(db, query="writeBlock SocketTimeoutException disk contention", limit=5)
        assert recall["hindsight_connected"] is True
        assert recall["retrieval_source"] == "hindsight_tempr"
        assert any(r["document_id"] == doc_id for r in recall["results"])
    finally:
        db.close()
        svc.close()
        Base.metadata.drop_all(bind=engine)


@pytest.mark.skipif(not _live_hindsight_available(), reason="Live Hindsight server not reachable at http://127.0.0.1:8888")
def test_fastapi_health_endpoint_connects_to_live_hindsight(monkeypatch):
    """Verify FastAPI /api/health reports connected=true against live Hindsight Docker."""
    monkeypatch.setenv("HINDSIGHT_MODE", "auto")
    monkeypatch.setenv("HINDSIGHT_BASE_URL", "http://127.0.0.1:8888")
    monkeypatch.setenv("HINDSIGHT_BANK_ID", "incident-response-kb")
    get_settings.cache_clear()

    import app.services.hindsight_memory as hm
    hm._memory_service = None

    from app.main import app

    with TestClient(app) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        data = r.json()
        assert data["hindsight"]["connected"] is True
        assert data["hindsight"]["mode"] == "hindsight_remote"
        assert data["hindsight"]["error"] is None
        assert data["hindsight"]["version"] is not None
