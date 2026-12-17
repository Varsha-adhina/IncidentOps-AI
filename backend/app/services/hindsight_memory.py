"""Hindsight long-term memory integration with resilient local embedding fallback.

Uses official `hindsight-client` async SDK methods (`aget_version`, `acreate_bank`,
`aretain`, `arecall`, `areflect`, `aclose`) executed on a dedicated single-event-loop
background runner so `aiohttp.ClientSession` always runs inside a Task on the same
loop across FastAPI's async lifespan, AnyIO threadpool workers, and CLI scripts.
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
import uuid
from concurrent.futures import Future
from datetime import datetime, timezone
from typing import Any, Coroutine, Dict, List, Optional, TypeVar

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import MemoryRecord
from app.services.embeddings import cosine_similarity, get_embedding_service

logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[a-zA-Z0-9_]{2,}")
_T = TypeVar("_T")


class _HindsightLoopRunner:
    """Owns a single persistent asyncio event loop thread for `hindsight_client`."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._started = threading.Event()

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is not None and not self._loop.is_closed() and self._thread and self._thread.is_alive():
                return self._loop

            self._started.clear()

            def _run() -> None:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._loop = loop
                self._started.set()
                try:
                    loop.run_forever()
                finally:
                    pending = asyncio.all_tasks(loop)
                    for task in pending:
                        task.cancel()
                    if pending:
                        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                    loop.close()

            self._thread = threading.Thread(target=_run, name="hindsight-client-loop", daemon=True)
            self._thread.start()
            self._started.wait(timeout=5.0)
            if self._loop is None:
                raise RuntimeError("Failed to start dedicated Hindsight asyncio event loop.")
            return self._loop

    def submit(self, coro: Coroutine[Any, Any, _T]) -> Future[_T]:
        loop = self._ensure_loop()
        return asyncio.run_coroutine_threadsafe(coro, loop)

    def run(self, coro: Coroutine[Any, Any, _T], timeout: float = 60.0) -> _T:
        future = self.submit(coro)
        return future.result(timeout=timeout)

    def stop(self) -> None:
        with self._lock:
            if self._loop is not None and not self._loop.is_closed():
                self._loop.call_soon_threadsafe(self._loop.stop)
            if self._thread is not None and self._thread.is_alive():
                self._thread.join(timeout=3.0)
            self._loop = None
            self._thread = None


class HindsightMemoryService:
    """Manages retain, recall, and reflect operations for incident knowledge & learning."""

    def __init__(self) -> None:
        self.settings = get_settings()
        self._runner = _HindsightLoopRunner()
        self._client = None
        self._client_key: Optional[tuple[str, str]] = None
        self._bank_initialized = False
        self._last_health_checked_at: float = 0.0
        self._health_ttl_seconds: float = 5.0
        self.last_status: Dict[str, Any] = {
            "mode": self.settings.hindsight_mode,
            "connected": False,
            "base_url": self.settings.hindsight_base_url,
            "bank_id": self.settings.hindsight_bank_id,
            "version": None,
            "error": None,
        }

    def _get_client(self):
        settings = get_settings()
        self.settings = settings
        if settings.hindsight_mode == "fallback":
            return None

        key = (settings.hindsight_base_url.rstrip("/"), settings.hindsight_api_key or "")
        if self._client is None or self._client_key != key:
            if self._client is not None:
                try:
                    self._runner.run(self._client.aclose(), timeout=5.0)
                except Exception:
                    pass
            from hindsight_client import Hindsight

            self._client = Hindsight(
                base_url=key[0],
                api_key=key[1] or None,
                timeout=45.0,
                max_attempts=2,
            )
            self._client_key = key
            self._bank_initialized = False
        return self._client

    def close(self) -> None:
        if self._client is not None:
            try:
                self._runner.run(self._client.aclose(), timeout=5.0)
            except Exception as exc:
                logger.debug("Error closing Hindsight client: %s", exc)
            self._client = None
            self._client_key = None
        self._runner.stop()

    async def aclose(self) -> None:
        await asyncio.to_thread(self.close)

    async def _async_ensure_bank_and_version(self, client: Any, bank_id: str) -> str:
        ver = await client.aget_version()
        version_str = getattr(ver, "api_version", None) or str(ver)
        if not self._bank_initialized:
            await client.acreate_bank(
                bank_id=bank_id,
                name="Incident Response Engineering Memory",
                mission=(
                    "Retain structured software incident summaries, log anomaly patterns, "
                    "confirmed root causes, troubleshooting actions, and verified resolutions "
                    "with strict provenance tracking."
                ),
                reflect_mission=(
                    "Synthesize evidence-backed root cause hypotheses and verified fixes "
                    "without fabricating historical incidents."
                ),
            )
            self._bank_initialized = True
        return version_str

    def check_health(self, force: bool = False) -> Dict[str, Any]:
        settings = get_settings()
        self.settings = settings
        if settings.hindsight_mode == "fallback":
            self.last_status = {
                "mode": "fallback",
                "connected": False,
                "base_url": settings.hindsight_base_url,
                "bank_id": settings.hindsight_bank_id,
                "version": None,
                "error": "Configured to run in local embedding fallback mode (HINDSIGHT_MODE=fallback).",
            }
            return self.last_status

        now = time.monotonic()
        if not force and self._last_health_checked_at > 0 and (now - self._last_health_checked_at) < self._health_ttl_seconds:
            return self.last_status

        self._last_health_checked_at = now
        base_url = settings.hindsight_base_url.rstrip("/")
        try:
            probe = httpx.get(f"{base_url}/health", timeout=1.5)
            probe.raise_for_status()
            client = self._get_client()
            version_str = self._runner.run(
                self._async_ensure_bank_and_version(client, settings.hindsight_bank_id),
                timeout=15.0,
            )
            self.last_status = {
                "mode": "hindsight_remote",
                "connected": True,
                "base_url": settings.hindsight_base_url,
                "bank_id": settings.hindsight_bank_id,
                "version": version_str,
                "error": None,
            }
        except Exception as exc:
            self.last_status = {
                "mode": "local_embedding_fallback",
                "connected": False,
                "base_url": settings.hindsight_base_url,
                "bank_id": settings.hindsight_bank_id,
                "version": None,
                "error": f"Hindsight server unreachable at {settings.hindsight_base_url}: {exc}",
            }
        return self.last_status

    async def acheck_health(self, force: bool = False) -> Dict[str, Any]:
        return await asyncio.to_thread(self.check_health, force)

    def _retain_via_hindsight(
        self,
        *,
        document_id: str,
        content: str,
        context: str,
        metadata: Dict[str, str],
        tags: List[str],
    ) -> str:
        """Retain content in Hindsight; falls back to chunks extraction if server LLM rejects service_tier."""
        client = self._get_client()
        ts = datetime.now(timezone.utc).isoformat()
        try:
            self._runner.run(
                client.aretain(
                    bank_id=self.settings.hindsight_bank_id,
                    content=content,
                    context=context,
                    document_id=document_id,
                    metadata=metadata,
                    tags=tags,
                    timestamp=ts,
                ),
                timeout=50.0,
            )
            return "retained_hindsight"
        except Exception as exc:
            err_str = str(exc)
            # If the Hindsight container's Groq integration uses service_tier='auto' on a standard org,
            # retry using 'chunks' extraction so memory retention still succeeds in Hindsight without LLM failure.
            if "service_tier" in err_str:
                logger.warning(
                    "Hindsight server LLM rejected service_tier during retain; switching bank '%s' "
                    "extraction mode to 'chunks' (set HINDSIGHT_API_LLM_GROQ_SERVICE_TIER=on_demand in Docker to use LLM extraction).",
                    self.settings.hindsight_bank_id,
                )
                try:
                    self._runner.run(
                        client.acreate_bank(
                            bank_id=self.settings.hindsight_bank_id,
                            retain_extraction_mode="chunks",
                        ),
                        timeout=15.0,
                    )
                    self._runner.run(
                        client.aretain(
                            bank_id=self.settings.hindsight_bank_id,
                            content=content,
                            context=context,
                            document_id=document_id,
                            metadata=metadata,
                            tags=tags,
                            timestamp=ts,
                        ),
                        timeout=50.0,
                    )
                    return "retained_hindsight"
                except Exception as retry_exc:
                    logger.warning("Hindsight retain retry in chunks mode failed (%s); storing in local fallback.", retry_exc)
                    return "retained_local_fallback"

            logger.warning("Hindsight retain failed (%s); storing in local fallback.", exc)
            return "retained_local_fallback"

    def retain_memory(
        self,
        db: Session,
        *,
        document_id: str,
        title: str,
        content: str,
        memory_type: str,
        source_type: str,
        provenance: str,
        incident_id: Optional[str] = None,
        tags: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        context: Optional[str] = None,
    ) -> MemoryRecord:
        """Retain a concise incident memory into Hindsight (if live) and local audit/fallback store."""
        tag_list = sorted(set((tags or []) + [f"type:{memory_type}", f"source:{source_type}"]))
        str_meta: Dict[str, str] = {
            "memory_type": memory_type,
            "source_type": source_type,
            "provenance": provenance[:240],
            "title": title[:200],
        }
        if incident_id:
            str_meta["incident_id"] = incident_id
        for k, v in (metadata or {}).items():
            str_meta[str(k)] = str(v)[:300]

        hindsight_status = "retained_local_fallback"
        health = self.check_health()
        if health["connected"]:
            hindsight_status = self._retain_via_hindsight(
                document_id=document_id,
                content=content,
                context=context or f"{memory_type} ({source_type})",
                metadata=str_meta,
                tags=tag_list,
            )

        embedder = get_embedding_service()
        embedding = embedder.embed_one(f"{title}\n{content}\n{' '.join(tag_list)}")

        existing = (
            db.query(MemoryRecord)
            .filter(MemoryRecord.document_id == document_id)
            .first()
        )
        if existing:
            existing.title = title
            existing.content = content
            existing.memory_type = memory_type
            existing.source_type = source_type
            existing.provenance = provenance
            existing.tags = tag_list
            existing.metadata_json = {**(metadata or {}), "embedding_backend": embedder.backend_name}
            existing.embedding_json = embedding
            existing.hindsight_status = hindsight_status
            db.commit()
            db.refresh(existing)
            return existing

        rec = MemoryRecord(
            id=f"MEM-{uuid.uuid4().hex[:10].upper()}",
            bank_id=self.settings.hindsight_bank_id,
            document_id=document_id,
            incident_id=incident_id,
            memory_type=memory_type,
            source_type=source_type,
            provenance=provenance,
            title=title,
            content=content,
            tags=tag_list,
            metadata_json={**(metadata or {}), "embedding_backend": embedder.backend_name},
            embedding_json=embedding,
            hindsight_status=hindsight_status,
        )
        db.add(rec)
        db.commit()
        db.refresh(rec)
        return rec

    @staticmethod
    def _keyword_overlap(query: str, text: str) -> float:
        q_tokens = set(_WORD_RE.findall(query.lower()))
        if not q_tokens:
            return 0.0
        t_tokens = set(_WORD_RE.findall(text.lower()))
        if not t_tokens:
            return 0.0
        return len(q_tokens & t_tokens) / max(1, len(q_tokens))

    @staticmethod
    def _extract_incident_id(doc_id: str, meta: Dict[str, Any], text: str) -> Optional[str]:
        inc_id = meta.get("incident_id")
        if inc_id:
            return str(inc_id)
        for candidate in (doc_id, text[:300]):
            m = re.search(r"\b(INC-\d{8}-[A-Z0-9]+)\b", candidate or "")
            if m:
                return m.group(1)
        return None

    def recall_similar(
        self,
        db: Session,
        *,
        query: str,
        limit: int = 5,
        tags: Optional[List[str]] = None,
        tags_match: str = "any",
        memory_types: Optional[List[str]] = None,
        exclude_incident_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Retrieve relevant historical memories from Hindsight TEMPR and/or local embeddings."""
        health = self.check_health()
        results: List[Dict[str, Any]] = []
        seen_docs = set()
        retrieval_source = "local_embedding_fallback"

        if health["connected"]:
            try:
                client = self._get_client()
                resp = self._runner.run(
                    client.arecall(
                        bank_id=self.settings.hindsight_bank_id,
                        query=query[:1800],
                        max_tokens=2048,
                        budget="mid",
                        tags=tags,
                        tags_match=tags_match,
                    ),
                    timeout=30.0,
                )
                retrieval_source = "hindsight_tempr"
                for item in getattr(resp, "results", []) or []:
                    meta = getattr(item, "metadata", None) or {}
                    doc_id = getattr(item, "document_id", None) or getattr(item, "id", "")
                    text_body = getattr(item, "text", "") or ""
                    item_tags = getattr(item, "tags", None) or []
                    inc_id = self._extract_incident_id(doc_id, meta, text_body)
                    mem_type = meta.get("memory_type") or (
                        "failed_attempt"
                        if ("type:failed_attempt" in item_tags or "unsuccessful_attempt" in item_tags or "ATTEMPT FAILED" in text_body)
                        else ("verified_resolution" if "type:verified_resolution" in item_tags else getattr(item, "type", "experience"))
                    )
                    if exclude_incident_id and inc_id == exclude_incident_id:
                        continue
                    if memory_types and mem_type not in memory_types:
                        continue
                    if doc_id in seen_docs:
                        continue
                    seen_docs.add(doc_id)
                    scores = getattr(item, "scores", None)
                    score_val = 0.75
                    if scores is not None:
                        for attr in ("combined", "score", "semantic", "rrf"):
                            val = getattr(scores, attr, None)
                            if isinstance(val, (int, float)):
                                score_val = float(val)
                                break
                    results.append({
                        "memory_id": getattr(item, "id", doc_id),
                        "document_id": doc_id,
                        "incident_id": inc_id,
                        "title": meta.get("title") or (getattr(item, "context", None) or "Hindsight Memory"),
                        "summary": text_body,
                        "memory_type": mem_type,
                        "source_type": meta.get("source_type", "hindsight"),
                        "provenance": meta.get("provenance", "Retrieved from Hindsight memory bank"),
                        "tags": item_tags,
                        "metadata": meta,
                        "similarity_score": round(min(1.0, max(0.0, score_val)), 4),
                        "memory_source": "hindsight_tempr",
                    })
            except Exception as exc:
                logger.warning("Hindsight recall failed (%s); falling back to local embeddings.", exc)

        # Hybrid local embedding + keyword recall (ensures KB + verified/failed local memories are ranked)
        embedder = get_embedding_service()
        query_vec = embedder.embed_one(query)
        query_obj = db.query(MemoryRecord)
        if memory_types:
            query_obj = query_obj.filter(MemoryRecord.memory_type.in_(memory_types))
        rows = query_obj.all()
        scored_local: List[Dict[str, Any]] = []

        for row in rows:
            if exclude_incident_id and row.incident_id == exclude_incident_id:
                continue
            if row.document_id in seen_docs:
                continue
            if tags and not any(t in (row.tags or []) for t in tags):
                continue

            sem = cosine_similarity(query_vec, row.embedding_json)
            kw = self._keyword_overlap(query, f"{row.title} {row.content}")
            verified_boost = 0.08 if row.memory_type == "verified_resolution" else 0.0
            combined = min(1.0, 0.70 * sem + 0.25 * kw + verified_boost)
            if combined < 0.12:
                continue

            scored_local.append({
                "memory_id": row.id,
                "document_id": row.document_id,
                "incident_id": row.incident_id,
                "title": row.title,
                "summary": row.content,
                "memory_type": row.memory_type,
                "source_type": row.source_type,
                "provenance": row.provenance,
                "tags": row.tags or [],
                "metadata": row.metadata_json or {},
                "similarity_score": round(combined, 4),
                "memory_source": "local_embedding_fallback" if not health["connected"] else "local_hybrid_supplement",
            })

        scored_local.sort(key=lambda r: r["similarity_score"], reverse=True)
        merged = results + scored_local
        merged.sort(key=lambda r: r["similarity_score"], reverse=True)

        return {
            "retrieval_source": retrieval_source if results else "local_embedding_fallback",
            "embedding_backend": embedder.backend_name,
            "hindsight_connected": health["connected"],
            "results": merged[:limit],
        }

    def recall_failed_attempts(
        self,
        db: Session,
        *,
        query: str,
        limit: int = 3,
        exclude_incident_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Explicitly retrieve relevant failed_attempt memories so unsuccessful actions are never missed."""
        payload = self.recall_similar(
            db,
            query=query,
            limit=limit,
            tags=["unsuccessful_attempt", "type:failed_attempt"],
            tags_match="any_strict",
            memory_types=["failed_attempt"],
            exclude_incident_id=exclude_incident_id,
        )
        return payload.get("results", [])

    def reflect_on_incident(self, query: str, context: Optional[str] = None) -> Optional[str]:
        """Ask Hindsight `reflect` to synthesize historical patterns if server is online."""
        health = self.check_health()
        if not health["connected"]:
            return None
        try:
            client = self._get_client()
            resp = self._runner.run(
                client.areflect(
                    bank_id=self.settings.hindsight_bank_id,
                    query=query[:1800],
                    budget="low",
                    context=context,
                ),
                timeout=45.0,
            )
            return getattr(resp, "text", None)
        except Exception as exc:
            logger.warning("Hindsight reflect failed: %s", exc)
            return None


_memory_service: Optional[HindsightMemoryService] = None


def get_memory_service() -> HindsightMemoryService:
    global _memory_service
    if _memory_service is None:
        _memory_service = HindsightMemoryService()
    return _memory_service
