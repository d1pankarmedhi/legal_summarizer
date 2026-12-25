from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import PageText
from app.services.cache import Cache
from app.services.chunker import build_chunks
from app.services.documents import DocumentStore
from app.services.qdrant_store import QdrantStore
from app.services.retrieval import retrieve
from app.services.segmenter import segment_pages

SAMPLE_PDF = Path(__file__).resolve().parent.parent / "data" / "sample-contract.pdf"


def make_settings(tmp_path: Path, **overrides) -> Settings:
    defaults = dict(
        cache_dir=tmp_path / "cache",
        use_cache=False,
        llm_provider="extractive",
        embedding_model=None,
        qdrant_url=None,
        ocr_fallback=False,
    )
    defaults.update(overrides)
    return Settings(**defaults)


def test_sample_contract_extraction_and_segmentation(tmp_path: Path) -> None:
    from app.services.pdf import extract_pages

    settings = make_settings(tmp_path)
    data = SAMPLE_PDF.read_bytes()
    pages, warnings, timings = extract_pages(data, settings)
    assert len(pages) == 10
    assert all(page.method == "text" for page in pages)
    assert warnings == []
    assert timings["extract_ms"] < 5000

    sections = segment_pages(pages)
    assert sections[0].heading == "Preamble"
    numbered = [section for section in sections if section.number is not None]
    assert [section.number for section in numbered] == list(range(1, 25))

    by_number = {section.number: section for section in numbered}
    assert by_number[1].heading == "DUTIES"
    assert by_number[5].heading == "INDEMNIFICATION FOR DAMAGES, TAXES AND CONTRIBUTIONS"
    assert by_number[5].page_start == 3
    assert by_number[6].heading == "INSURANCE"
    assert by_number[16].heading == "SAFETY"
    assert by_number[16].page_start == 8
    assert by_number[21].heading == "NONASSIGNMENT"
    assert by_number[24].heading == "COMPLETE AGREEMENT"
    assert "CONSULTANT" in by_number[1].text
    assert "PROFESSIONAL SERVICES AGREEMENT" in sections[0].text

    # No section text is dropped into a bogus heading bucket.
    assert all(len(section.text) > 0 for section in numbered)
    assert sum(len(section.text) for section in sections) > 25000

    chunks = build_chunks("doc_test", sections, chunk_size=1200, overlap=150)
    assert len(chunks) >= 25
    assert all(len(chunk.text) <= 1400 for chunk in chunks)
    assert all(chunk.id.startswith("doc_test-c") for chunk in chunks)
    # Chunks never cross section boundaries.
    for chunk in chunks:
        section = sections[chunk.section_index]
        assert chunk.heading == section.heading
        section_words = set(section.text.split())
        assert all(word in section_words for word in chunk.text.split())

    index_path = SAMPLE_PDF
    assert index_path.exists()


def test_fallback_segmentation_without_numbered_sections() -> None:
    pages = [
        PageText(
            number=1,
            text=(
                "MASTER SERVICES AGREEMENT\n\n"
                "This agreement is made between Acme Corp and Beta LLC.\n\n"
                "ARTICLE 1 SCOPE OF SERVICES\n"
                "Beta shall provide consulting services described in Exhibit A.\n\n"
                "ARTICLE 2 FEES\n"
                "Acme shall pay Beta on the schedule below.\n"
            ),
            method="text",
        )
    ]
    sections = segment_pages(pages)
    headings = [section.heading for section in sections]
    assert any("SCOPE" in heading for heading in headings)
    assert any("FEES" in heading for heading in headings)
    combined = "\n".join(section.text for section in sections)
    assert "Acme shall pay Beta" in combined
    assert "consulting services" in combined


def test_hybrid_retrieval_ranks_relevant_sections(tmp_path: Path) -> None:
    async def run() -> None:
        settings = make_settings(tmp_path)
        cache = Cache(settings)
        qdrant = QdrantStore(settings)
        store = DocumentStore(settings, cache, qdrant)
        record = await store.ingest(SAMPLE_PDF.read_bytes(), "sample-contract.pdf")
        try:
            assert len(record.document.sections) == 25
            assert record.document.extraction == {"text": 10, "ocr": 0, "empty": 0}
            assert record.collection == "legal_chunks_384"
            assert record.vector_mode == "hash:384"

            expected = {
                "insurance": 6,
                "indemnification": 5,
                "early termination": 4,
                "payment terms": 2,
                "harassment": 9,
                "safety": 16,
            }
            for query, section_no in expected.items():
                results = await retrieve(record, query, settings)
                assert results, f"no results for {query}"
                assert results[0][0].section_no == section_no, query

            metadata = store.metadata(record)
            assert metadata["vector_store"]["type"] == "qdrant"
            assert metadata["vector_store"]["points"] == len(record.document.chunks)
            assert metadata["chunk_count"] == len(record.document.chunks)
        finally:
            await asyncio.to_thread(qdrant.close)

    asyncio.run(run())


def test_summary_cache_roundtrip(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, use_cache=True)
    cache = Cache(settings)
    key = Cache.summary_key("abc", "Insurance", "extractive", "extractive", settings)
    assert key == Cache.summary_key("abc", " insurance ", "extractive", "extractive", settings)
    assert cache.load_summary(key) is None
    cache.save_summary(key, {"summary": "cached", "found": True, "citations": [], "mode": "x"})
    loaded = cache.load_summary(key)
    assert loaded is not None and loaded["summary"] == "cached"


def _wait_for_job(client: TestClient, job_id: str, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200
        snapshot = response.json()
        if snapshot["status"] in {"done", "failed"}:
            return snapshot
        time.sleep(0.05)
    raise AssertionError("job did not finish in time")


def test_api_upload_stream_and_reuse(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert health["status"] == "ok"
        assert health["llm"]["provider"] == "extractive"
        assert health["vector_store"]["type"] == "qdrant"
        assert health["vector_store"]["reachable"] is True
        assert health["limits"]["max_clauses"] == 8

        clauses = ["insurance", "indemnification", "quantum entanglement"]
        response = client.post(
            "/api/documents",
            files={"file": ("sample-contract.pdf", SAMPLE_PDF.read_bytes(), "application/pdf")},
            data={"clauses": json.dumps(clauses)},
        )
        assert response.status_code == 202, response.text
        payload = response.json()
        document_id = payload["document_id"]
        job_id = payload["job_id"]

        snapshot = _wait_for_job(client, job_id)
        assert snapshot["status"] == "done", snapshot
        assert snapshot["document"]["page_count"] == 10
        assert snapshot["document"]["section_count"] == 25
        results = {item["clause"]: item for item in snapshot["clauses"]}
        assert results["insurance"]["found"] is True
        assert results["insurance"]["citations"][0]["section_no"] == 6
        assert results["indemnification"]["citations"][0]["section_no"] == 5
        assert results["quantum entanglement"]["found"] is False
        assert results["quantum entanglement"]["summary"] == "Clause Not Found"
        assert results["quantum entanglement"]["citations"] == []

        stream = client.get(f"/api/jobs/{job_id}/stream")
        body = stream.text
        assert "clause_done" in body and '"type": "done"' in body
        assert "id: 0\ndata:" in body

        resumed = client.get(
            f"/api/jobs/{job_id}/stream", headers={"Last-Event-ID": "1"}
        )
        assert resumed.text.startswith("id: 2\ndata:")

        # Reuse the cached in-memory index with a new clause.
        summary_response = client.post(
            f"/api/documents/{document_id}/summarize",
            json={"clauses": ["payment terms"]},
        )
        assert summary_response.status_code == 202
        second_job = _wait_for_job(client, summary_response.json()["job_id"])
        assert second_job["status"] == "done"
        assert second_job["clauses"][0]["found"] is True
        assert second_job["clauses"][0]["citations"][0]["section_no"] == 2

        doc_meta = client.get(f"/api/documents/{document_id}").json()
        assert doc_meta["vector_store"]["type"] == "qdrant"
        assert len(doc_meta["sections"]) == 25


def test_api_validation_errors(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        bad_type = client.post(
            "/api/documents",
            files={"file": ("notes.txt", b"hello", "text/plain")},
        )
        assert bad_type.status_code == 400

        not_pdf = client.post(
            "/api/documents",
            files={"file": ("fake.pdf", b"not really a pdf", "application/pdf")},
        )
        assert not_pdf.status_code == 400

        too_many = client.post(
            "/api/documents",
            files={"file": ("sample-contract.pdf", SAMPLE_PDF.read_bytes(), "application/pdf")},
            data={"clauses": json.dumps([f"clause {i}" for i in range(9)])},
        )
        assert too_many.status_code == 400

        summary_missing = client.post(
            "/api/documents/doc_missing/summarize", json={"clauses": ["insurance"]}
        )
        assert summary_missing.status_code == 404
