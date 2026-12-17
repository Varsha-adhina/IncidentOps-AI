"""Open-source embedding service using FastEmbed with lightweight deterministic fallback."""

from __future__ import annotations

import hashlib
import logging
import math
import re
from typing import Iterable, List, Optional

import numpy as np

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+")
_FALLBACK_DIM = 256


class EmbeddingService:
    """Generates dense normalized embeddings for semantic incident retrieval."""

    def __init__(self) -> None:
        self._model = None
        self._init_attempted = False
        self.backend_name = "uninitialized"

    def _ensure_model(self) -> None:
        if self._init_attempted:
            return
        self._init_attempted = True
        settings = get_settings()
        from app.core.config import PROJECT_ROOT

        cache_dir = PROJECT_ROOT / "data" / "models_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        has_cached = any(cache_dir.rglob("*.onnx"))
        try:
            from fastembed import TextEmbedding

            self._model = TextEmbedding(
                model_name=settings.embedding_model,
                cache_dir=str(cache_dir),
                local_files_only=has_cached,
            )
            self.backend_name = f"fastembed:{settings.embedding_model}"
        except Exception as exc:
            logger.warning("FastEmbed unavailable (%s); using deterministic hash-projection embeddings.", exc)
            self._model = None
            self.backend_name = "hash_projection_fallback"

    @staticmethod
    def _fallback_embed(text: str) -> List[float]:
        vec = np.zeros(_FALLBACK_DIM, dtype=np.float32)
        tokens = _TOKEN_RE.findall(text.lower())
        if not tokens:
            return vec.tolist()
        for tok in tokens:
            digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % _FALLBACK_DIM
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign
        # Also add character 3-gram features for partial template matching
        joined = " ".join(tokens)
        for i in range(max(0, len(joined) - 2)):
            tri = joined[i : i + 3]
            digest = hashlib.blake2b(tri.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % _FALLBACK_DIM
            vec[idx] += 0.25 if (digest[4] & 1) == 0 else -0.25
        norm = float(np.linalg.norm(vec))
        if norm > 0:
            vec /= norm
        return vec.tolist()

    def embed_texts(self, texts: Iterable[str]) -> List[List[float]]:
        items = [t if t and t.strip() else "empty" for t in texts]
        if not items:
            return []
        self._ensure_model()
        if self._model is not None:
            try:
                vectors = list(self._model.embed(items))
                result: List[List[float]] = []
                for v in vectors:
                    arr = np.asarray(v, dtype=np.float32)
                    norm = float(np.linalg.norm(arr))
                    if norm > 0:
                        arr /= norm
                    result.append(arr.tolist())
                return result
            except Exception as exc:
                logger.warning("FastEmbed inference failed (%s); falling back to hash projection.", exc)
                self.backend_name = "hash_projection_fallback"
        return [self._fallback_embed(t) for t in items]

    def embed_one(self, text: str) -> List[float]:
        return self.embed_texts([text])[0]


def cosine_similarity(a: Optional[List[float]], b: Optional[List[float]]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (na * nb)))


_embedding_service: Optional[EmbeddingService] = None


def get_embedding_service() -> EmbeddingService:
    global _embedding_service
    if _embedding_service is None:
        _embedding_service = EmbeddingService()
    return _embedding_service
