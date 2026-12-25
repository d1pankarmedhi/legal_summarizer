from __future__ import annotations

import asyncio
import statistics
from pathlib import Path

from app.config import Settings
from app.services.cache import Cache
from app.services.documents import DocumentStore
from app.services.embeddings import _hash_embed
from app.services.llm import build_context, build_messages
from app.services.qdrant_store import QdrantStore
from app.services.retrieval import retrieve
from scripts.evaluate_retrieval import QUERIES, SAMPLE_PDF, metrics_for, ranked_sections


def _settings(tmp_path: Path, **overrides) -> Settings:
    defaults = dict(
        cache_dir=tmp_path / "cache",
        use_cache=False,
        llm_provider="extractive",
        embedding_model=None,
        qdrant_url=None,
        ocr_fallback=False,
        top_k=6,
    )
    defaults.update(overrides)
    return Settings(**defaults)


def test_retrieval_quality_regression(tmp_path: Path) -> None:
    async def run() -> None:
        settings = _settings(tmp_path)
        cache = Cache(settings)
        qdrant = QdrantStore(settings)
        store = DocumentStore(settings, cache, qdrant)
        record = await store.ingest(SAMPLE_PDF.read_bytes(), "sample-contract.pdf")
        try:
            positives: list[dict] = []
            negatives: list[dict] = []
            for item in QUERIES:
                results = await retrieve(record, item["query"], settings)
                metric = metrics_for(item["gold"], results)
                if item["kind"] == "negative":
                    negatives.append(metric)
                else:
                    positives.append(metric)
                if item["query"] == "quantum entanglement":
                    assert results == []
                if item["query"] == "modification of agreement":
                    assert ranked_sections(results)[0] == 17
                if item["query"] == "insurance":
                    counts: dict[int, int] = {}
                    for chunk, _score in results:
                        key = chunk.section_index
                        counts[key] = counts.get(key, 0) + 1
                    assert max(counts.values()) <= 2

            recall = statistics.mean(m["recall"] for m in positives)
            mrr = statistics.mean(m["mrr"] for m in positives)
            ndcg = statistics.mean(m["ndcg"] for m in positives)
            hit1 = statistics.mean(m["hit1"] for m in positives)
            not_found = statistics.mean(1 - m["false_found"] for m in negatives)
            assert recall >= 0.98
            assert mrr >= 0.90
            assert ndcg >= 0.92
            assert hit1 >= 0.85
            assert not_found >= 0.70
        finally:
            await asyncio.to_thread(qdrant.close)

    asyncio.run(run())


def test_hash_embedding_ignores_boilerplate_and_is_normalized() -> None:
    vector = _hash_embed("insurance coverage obligations", 384)
    assert len(vector) == 384
    assert abs(sum(v * v for v in vector) ** 0.5 - 1.0) < 1e-6
    # A query made only of stopwords/generic terms becomes an empty vector.
    assert all(value == 0.0 for value in _hash_embed("the agreement of the contract", 384))


def test_summary_cache_key_tracks_retrieval_settings(tmp_path: Path) -> None:
    base = _settings(tmp_path)
    key = Cache.summary_key("docsha", "insurance", "extractive", "extractive", base)
    assert key != Cache.summary_key(
        "docsha", "insurance", "extractive", "extractive", _settings(tmp_path, chunk_size=800)
    )
    assert key != Cache.summary_key(
        "docsha",
        "insurance",
        "extractive",
        "extractive",
        _settings(tmp_path, embedding_model="text-embedding-3-small"),
    )


def test_context_truncation_preserves_headers() -> None:
    from app.models import Chunk

    chunks = [
        Chunk(
            id=f"c{i}",
            index=i,
            section_index=i,
            section_no=i + 1,
            heading=f"SECTION {i + 1}",
            text="word " * 400,
            page_start=i + 1,
            page_end=i + 1,
        )
        for i in range(6)
    ]
    context = build_context(chunks, max_chars=3000)
    assert "[Source 1 | Section 1 — SECTION 1 | page 1]" in context
    assert len(context) <= 3100
    messages = build_messages("insurance", chunks)
    assert "[Source 1" in messages[1]["content"]
