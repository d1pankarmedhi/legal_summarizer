from __future__ import annotations

import asyncio
import logging
import re
import time

from app.config import Settings
from app.models import Chunk, Citation, ClauseResult
from app.services.cache import Cache
from app.services.documents import DocumentRecord, DocumentStore
from app.services.jobs import Job
from app.services.llm import NOT_FOUND, ProviderInfo, resolve_provider, stream_summary
from app.services.retrieval import retrieve

logger = logging.getLogger(__name__)


def build_citations(retrieved: list[tuple[Chunk, float]], limit: int = 3) -> list[Citation]:
    seen: dict[tuple, Citation] = {}
    for chunk, score in retrieved:
        key = (chunk.section_no, chunk.heading, chunk.page_start, chunk.page_end)
        if key not in seen:
            seen[key] = Citation(
                section_no=chunk.section_no,
                heading=chunk.heading,
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                score=round(float(score), 4),
            )
        if len(seen) >= limit:
            break
    return list(seen.values())


def clean_summary(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    return text


def _cache_payload(result: ClauseResult) -> dict:
    return {
        "summary": result.summary,
        "found": result.found,
        "mode": result.mode,
        "citations": [citation.model_dump() for citation in result.citations],
    }


async def _summarize_clause(
    job: Job,
    index: int,
    clause: str,
    record: DocumentRecord,
    provider: ProviderInfo,
    settings: Settings,
    cache: Cache,
    semaphore: asyncio.Semaphore,
) -> None:
    started = time.perf_counter()
    result = ClauseResult(index=index, clause=clause, mode=provider.name)
    job.update_result(result)
    await job.publish("clause_start", index=index, clause=clause, mode=provider.name)

    pieces: list[str] = []
    try:
        retrieve_started = time.perf_counter()
        retrieved = await retrieve(record, clause, settings)
        result.timings["retrieve_ms"] = round((time.perf_counter() - retrieve_started) * 1000, 2)
        result.citations = build_citations(retrieved)

        cache_key = Cache.summary_key(
            record.document.sha256, clause, provider.name, provider.model, settings
        )
        cached = await asyncio.to_thread(cache.load_summary, cache_key)
        if cached:
            result.summary = cached.get("summary", "")
            result.found = bool(cached.get("found", True))
            result.mode = cached.get("mode", provider.name)
            result.cached = True
            citations = cached.get("citations")
            if isinstance(citations, list):
                try:
                    result.citations = [Citation.model_validate(item) for item in citations]
                except Exception:
                    pass
            result.timings["total_ms"] = round((time.perf_counter() - started) * 1000, 2)
            if result.summary:
                await job.publish("clause_delta", index=index, delta=result.summary)
            job.update_result(result)
            await job.publish("clause_done", **result.model_dump())
            return

        if not retrieved:
            result.summary = NOT_FOUND
            result.found = False
            result.citations = []
            result.timings["total_ms"] = round((time.perf_counter() - started) * 1000, 2)
            await job.publish("clause_delta", index=index, delta=result.summary)
            await asyncio.to_thread(cache.save_summary, cache_key, _cache_payload(result))
            job.update_result(result)
            await job.publish("clause_done", **result.model_dump())
            return

        async with semaphore:
            llm_started = time.perf_counter()
            try:
                async for delta in stream_summary(
                    provider, clause, [chunk for chunk, _ in retrieved], settings
                ):
                    pieces.append(delta)
                    await job.publish("clause_delta", index=index, delta=delta)
            finally:
                result.timings["llm_ms"] = round((time.perf_counter() - llm_started) * 1000, 2)

        raw = clean_summary("".join(pieces))
        if raw and not raw.lower().startswith(NOT_FOUND.lower()):
            result.summary = raw
            result.found = True
        else:
            result.summary = NOT_FOUND
            result.found = False
            result.citations = []
        result.timings["total_ms"] = round((time.perf_counter() - started) * 1000, 2)
        await asyncio.to_thread(cache.save_summary, cache_key, _cache_payload(result))
    except Exception as exc:
        logger.exception("Clause summarization failed for %r", clause)
        result.error = f"{type(exc).__name__}: {exc}"
        result.summary = clean_summary("".join(pieces)) if pieces else result.summary
        result.found = False
        result.timings["total_ms"] = round((time.perf_counter() - started) * 1000, 2)

    job.update_result(result)
    await job.publish("clause_done", **result.model_dump())


async def _summarize_all(
    job: Job, record: DocumentRecord, settings: Settings, cache: Cache
) -> None:
    if not job.clauses:
        return
    provider = await resolve_provider(settings)
    job.provider = {"name": provider.name, "model": provider.model}
    await job.publish("provider", provider=job.provider)
    await job.set_stage("summarizing", f"Summarizing {len(job.clauses)} clause(s) with {provider.model}")
    semaphore = asyncio.Semaphore(max(1, settings.max_concurrency))
    started = time.perf_counter()
    tasks = [
        asyncio.create_task(
            _summarize_clause(job, index, clause, record, provider, settings, cache, semaphore)
        )
        for index, clause in enumerate(job.clauses)
    ]
    await asyncio.gather(*tasks)
    job.timings["summarize_ms"] = round((time.perf_counter() - started) * 1000, 2)


async def run_upload_job(
    job: Job, data: bytes, settings: Settings, store: DocumentStore, cache: Cache
) -> None:
    started = time.perf_counter()
    try:
        await job.set_stage("extracting", "Reading PDF text layer")
        record = await store.ingest(data, job.filename)
        job.document_id = record.document.id
        job.document = store.metadata(record)
        await job.publish("document", document=job.document)
        extraction = record.document.extraction
        await job.set_stage(
            "indexing",
            f"Indexed {len(record.document.chunks)} chunks from {len(record.document.sections)} sections",
        )
        await job.publish(
            "indexed",
            chunk_count=len(record.document.chunks),
            section_count=len(record.document.sections),
            extraction=extraction,
            cached=record.cached_document,
        )
        await _summarize_all(job, record, settings, cache)
        job.timings["total_ms"] = round((time.perf_counter() - started) * 1000, 2)
        await job.publish(
            "done",
            document_id=job.document_id,
            timings=job.timings,
            clauses=[job.results[i].model_dump() for i in sorted(job.results)],
        )
        await job.finish("done")
    except ValueError as exc:
        await _fail_job(job, str(exc))
    except Exception as exc:
        logger.exception("Upload pipeline failed")
        await _fail_job(job, f"{type(exc).__name__}: {exc}")


async def run_summarize_job(
    job: Job, clauses: list[str], settings: Settings, store: DocumentStore, cache: Cache
) -> None:
    started = time.perf_counter()
    try:
        record = store.get(job.document_id)
        if record is None:
            raise ValueError("Document session expired; please upload the PDF again.")
        job.clauses = clauses
        job.results = {}
        for index, clause in enumerate(clauses):
            job.results[index] = ClauseResult(index=index, clause=clause, mode="pending")
        job.document = store.metadata(record)
        await job.publish("document", document=job.document)
        await _summarize_all(job, record, settings, cache)
        job.timings["total_ms"] = round((time.perf_counter() - started) * 1000, 2)
        await job.publish(
            "done",
            document_id=job.document_id,
            timings=job.timings,
            clauses=[job.results[i].model_dump() for i in sorted(job.results)],
        )
        await job.finish("done")
    except ValueError as exc:
        await _fail_job(job, str(exc))
    except Exception as exc:
        logger.exception("Summarize pipeline failed")
        await _fail_job(job, f"{type(exc).__name__}: {exc}")


async def _fail_job(job: Job, message: str) -> None:
    job.error = message
    await job.publish("error", message=message)
    await job.finish("failed", error=message)
