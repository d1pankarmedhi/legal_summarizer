from __future__ import annotations

import logging
import threading
import time
import uuid

from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels

from app.config import Settings
from app.models import Chunk

logger = logging.getLogger(__name__)

_NAMESPACE = uuid.UUID("6f9c1c1a-4a0e-4f9e-9b5e-5f3f4c0a9b11")


class QdrantStore:
    """Thin wrapper around Qdrant used for dense chunk retrieval.

    Connects to a Qdrant server when QDRANT_URL is set (Docker service),
    otherwise runs qdrant-client's embedded local store under the cache dir.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.mode = "remote" if settings.qdrant_url else "local"
        self.url = settings.qdrant_url
        self.local_path = settings.cache_dir / "qdrant"
        self._client: QdrantClient | None = None
        self._lock = threading.RLock()

    def _get_client(self) -> QdrantClient:
        with self._lock:
            if self._client is None:
                if self.settings.qdrant_url:
                    self._client = QdrantClient(
                        url=self.settings.qdrant_url,
                        api_key=self.settings.qdrant_api_key,
                        timeout=self.settings.qdrant_timeout_seconds,
                    )
                else:
                    self.local_path.mkdir(parents=True, exist_ok=True)
                    self._client = QdrantClient(path=str(self.local_path))
            return self._client

    def ensure_collection(self, dim: int) -> str:
        name = f"{self.settings.qdrant_collection}_{dim}"
        last_error: Exception | None = None
        attempts = 5 if self.mode == "remote" else 1
        for attempt in range(attempts):
            try:
                with self._lock:
                    client = self._get_client()
                    if not client.collection_exists(name):
                        client.create_collection(
                            collection_name=name,
                            vectors_config=qmodels.VectorParams(
                                size=dim, distance=qmodels.Distance.COSINE
                            ),
                        )
                        if self.mode == "remote":
                            try:
                                client.create_payload_index(
                                    collection_name=name,
                                    field_name="doc_id",
                                    field_schema=qmodels.PayloadSchemaType.KEYWORD,
                                )
                            except Exception as exc:
                                logger.warning("Could not create doc_id payload index: %s", exc)
                return name
            except Exception as exc:
                last_error = exc
                if attempt + 1 < attempts:
                    time.sleep(0.5 * (attempt + 1))
        raise RuntimeError(f"Could not reach Qdrant at {self.url or self.local_path}: {last_error}")

    def upsert_chunks(
        self, collection: str, doc_id: str, chunks: list[Chunk], vectors: list[list[float]]
    ) -> int:
        if len(chunks) != len(vectors):
            raise ValueError("Chunk and vector counts do not match.")
        points = [
            qmodels.PointStruct(
                id=str(uuid.uuid5(_NAMESPACE, chunk.id)),
                vector=vector,
                payload={
                    "doc_id": doc_id,
                    "chunk_id": chunk.id,
                    "index": chunk.index,
                    "section_index": chunk.section_index,
                    "section_no": chunk.section_no,
                    "heading": chunk.heading,
                    "text": chunk.text,
                    "page_start": chunk.page_start,
                    "page_end": chunk.page_end,
                },
            )
            for chunk, vector in zip(chunks, vectors, strict=True)
        ]
        with self._lock:
            client = self._get_client()
            for start in range(0, len(points), 128):
                client.upsert(
                    collection_name=collection,
                    points=points[start : start + 128],
                    wait=True,
                )
        return len(points)

    def search(
        self, collection: str, doc_id: str, query_vector: list[float], limit: int
    ) -> list[tuple[Chunk, float]]:
        with self._lock:
            client = self._get_client()
            response = client.query_points(
                collection_name=collection,
                query=query_vector,
                query_filter=qmodels.Filter(
                    must=[
                        qmodels.FieldCondition(
                            key="doc_id", match=qmodels.MatchValue(value=doc_id)
                        )
                    ]
                ),
                limit=limit,
                with_payload=True,
            )
        results: list[tuple[Chunk, float]] = []
        for point in response.points:
            payload = point.payload or {}
            try:
                chunk = Chunk(
                    id=payload["chunk_id"],
                    index=payload["index"],
                    section_index=payload["section_index"],
                    section_no=payload.get("section_no"),
                    heading=payload["heading"],
                    text=payload["text"],
                    page_start=payload["page_start"],
                    page_end=payload["page_end"],
                )
            except Exception:
                continue
            results.append((chunk, float(point.score)))
        return results

    def status(self) -> dict:
        info = {
            "type": "qdrant",
            "mode": self.mode,
            "location": self.url or str(self.local_path),
            "collection_prefix": self.settings.qdrant_collection,
            "reachable": False,
        }
        try:
            with self._lock:
                self._get_client().get_collections()
            info["reachable"] = True
        except Exception as exc:
            info["error"] = str(exc)
        return info

    def close(self) -> None:
        with self._lock:
            if self._client is not None:
                try:
                    self._client.close()
                except Exception:
                    pass
                self._client = None
