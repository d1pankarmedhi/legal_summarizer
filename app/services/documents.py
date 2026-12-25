from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass, field

from app.config import Settings
from app.models import Chunk, ExtractedDocument, PageText
from app.services.cache import Cache
from app.services.chunker import build_chunks
from app.services.embeddings import vectorize
from app.services.pdf import extract_pages
from app.services.qdrant_store import QdrantStore
from app.services.retrieval import BM25Index, build_bm25_index
from app.services.segmenter import segment_pages

logger = logging.getLogger(__name__)


def _page_methods(pages: list[PageText]) -> dict[str, int]:
    counts = {"text": 0, "ocr": 0, "empty": 0}
    for page in pages:
        counts[page.method] = counts.get(page.method, 0) + 1
    return counts


def _parse_sync(
    data: bytes,
    filename: str,
    doc_id: str,
    sha256: str,
    settings: Settings,
) -> ExtractedDocument:
    started = time.perf_counter()
    pages, warnings, extract_timings = extract_pages(data, settings)
    extracted_at = time.perf_counter()
    sections = segment_pages(pages)
    segmented_at = time.perf_counter()
    chunks = build_chunks(
        doc_id, sections, chunk_size=settings.chunk_size, overlap=settings.chunk_overlap
    )
    chunked_at = time.perf_counter()
    char_count = sum(len(page.text) for page in pages)

    return ExtractedDocument(
        id=doc_id,
        filename=filename,
        sha256=sha256,
        page_count=len(pages),
        char_count=char_count,
        sections=sections,
        chunks=chunks,
        extraction=_page_methods(pages),
        warnings=warnings,
        timings={
            "extract_ms": extract_timings["extract_ms"],
            "segment_ms": round((segmented_at - extracted_at) * 1000, 2),
            "chunk_ms": round((chunked_at - segmented_at) * 1000, 2),
            "parse_total_ms": round((time.perf_counter() - started) * 1000, 2),
        },
    )


@dataclass
class DocumentRecord:
    document: ExtractedDocument
    index: BM25Index
    qdrant: QdrantStore | None = None
    collection: str | None = None
    vector_mode: str = ""
    vector_dim: int = 0
    chunks_by_id: dict[str, Chunk] = field(default_factory=dict)
    timings: dict[str, float | bool] = field(default_factory=dict)
    cached_document: bool = False


class DocumentStore:
    def __init__(
        self, settings: Settings, cache: Cache, qdrant: QdrantStore, max_records: int = 64
    ) -> None:
        self.settings = settings
        self.cache = cache
        self.qdrant = qdrant
        self.max_records = max_records
        self._records: OrderedDict[str, DocumentRecord] = OrderedDict()
        self._locks: dict[str, asyncio.Lock] = {}

    async def ingest(self, data: bytes, filename: str) -> DocumentRecord:
        sha256 = hashlib.sha256(data).hexdigest()
        doc_id = f"doc_{sha256[:16]}"

        existing = self._records.get(doc_id)
        if existing is not None:
            self._records.move_to_end(doc_id)
            return existing

        lock = self._locks.setdefault(doc_id, asyncio.Lock())
        async with lock:
            existing = self._records.get(doc_id)
            if existing is not None:
                return existing

            started = time.perf_counter()
            document = await asyncio.to_thread(self.cache.load_document, sha256)
            cached_document = document is not None
            if document is None:
                document = await asyncio.to_thread(
                    _parse_sync, data, filename, doc_id, sha256, self.settings
                )
                await asyncio.to_thread(self.cache.save_document, document)

            bm25_started = time.perf_counter()
            index = await asyncio.to_thread(build_bm25_index, document.chunks)
            bm25_ms = round((time.perf_counter() - bm25_started) * 1000, 2)

            vector_started = time.perf_counter()
            texts = [f"{chunk.heading}\n{chunk.text}" for chunk in document.chunks]
            vectors, vector_mode = await vectorize(texts, self.settings)
            vectorize_ms = round((time.perf_counter() - vector_started) * 1000, 2)

            collection: str | None = None
            vector_dim = len(vectors[0]) if vectors else 0
            qdrant_started = time.perf_counter()
            if document.chunks and vectors:
                try:
                    collection = await asyncio.to_thread(
                        self.qdrant.ensure_collection, vector_dim
                    )
                    await asyncio.to_thread(
                        self.qdrant.upsert_chunks,
                        collection,
                        doc_id,
                        document.chunks,
                        vectors,
                    )
                except Exception as exc:
                    logger.warning("Qdrant unavailable, falling back to BM25 only: %s", exc)
                    document.warnings.append(
                        "Qdrant unavailable; using BM25 keyword retrieval only."
                    )
                    collection = None
            qdrant_ms = round((time.perf_counter() - qdrant_started) * 1000, 2)
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            timings: dict[str, float | bool] = {
                **document.timings,
                "bm25_ms": bm25_ms,
                "vectorize_ms": vectorize_ms,
                "qdrant_ms": qdrant_ms,
                "total_ingest_ms": elapsed_ms,
                "cached_document": cached_document,
            }
            record = DocumentRecord(
                document=document,
                index=index,
                qdrant=self.qdrant,
                collection=collection,
                vector_mode=vector_mode,
                vector_dim=vector_dim,
                chunks_by_id={chunk.id: chunk for chunk in document.chunks},
                timings=timings,
                cached_document=cached_document,
            )
            self._records[doc_id] = record
            self._records.move_to_end(doc_id)
            while len(self._records) > self.max_records:
                self._records.popitem(last=False)
            return record

    def get(self, doc_id: str) -> DocumentRecord | None:
        record = self._records.get(doc_id)
        if record is not None:
            self._records.move_to_end(doc_id)
        return record

    def metadata(self, record: DocumentRecord) -> dict:
        document = record.document
        return {
            "id": document.id,
            "filename": document.filename,
            "sha256": document.sha256,
            "page_count": document.page_count,
            "char_count": document.char_count,
            "section_count": len(document.sections),
            "chunk_count": len(document.chunks),
            "sections": [
                {
                    "index": index,
                    "number": section.number,
                    "heading": section.heading,
                    "page_start": section.page_start,
                    "page_end": section.page_end,
                    "chars": len(section.text),
                }
                for index, section in enumerate(document.sections)
            ],
            "extraction": document.extraction,
            "vector_store": {
                "type": "qdrant",
                "collection": record.collection,
                "vectors": record.vector_mode,
                "dim": record.vector_dim,
                "points": len(document.chunks),
            },
            "warnings": document.warnings,
            "timings": record.timings,
            "cached": record.cached_document,
        }
