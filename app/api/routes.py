from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Annotated

from fastapi import APIRouter, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse

from app.config import Settings
from app.models import SummarizeRequest
from app.services.llm import resolve_provider
from app.services.pipeline import run_summarize_job, run_upload_job

router = APIRouter(prefix="/api")


def _normalize_clauses(raw: list[str], settings: Settings) -> list[str]:
    clauses: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            raise ValueError("Each clause must be a string.")
        clause = " ".join(item.split()).strip()
        if not clause:
            continue
        if len(clause) > 200:
            raise ValueError("Clauses must be 200 characters or fewer.")
        key = clause.lower()
        if key in seen:
            continue
        seen.add(key)
        clauses.append(clause)
    if len(clauses) > settings.max_clauses:
        raise ValueError(f"At most {settings.max_clauses} clauses can be summarized per run.")
    return clauses


def _parse_clause_form(raw: str | None, settings: Settings) -> list[str]:
    if raw is None or not raw.strip():
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="clauses must be a JSON array of strings") from exc
    if not isinstance(parsed, list):
        raise HTTPException(status_code=400, detail="clauses must be a JSON array of strings")
    try:
        return _normalize_clauses(parsed, settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/health")
async def health(request: Request) -> dict:
    settings: Settings = request.app.state.settings
    provider = await resolve_provider(settings)
    vector_store = await asyncio.to_thread(request.app.state.qdrant.status)
    return {
        "status": "ok",
        "app": settings.app_name,
        "llm": {"provider": provider.name, "model": provider.model},
        "vector_store": vector_store,
        "limits": {
            "max_upload_mb": settings.max_upload_mb,
            "max_pages": settings.max_pages,
            "max_clauses": settings.max_clauses,
        },
    }


@router.post("/documents", status_code=202)
async def upload_document(
    request: Request,
    file: Annotated[UploadFile, File()],
    clauses: Annotated[str | None, Form()] = None,
) -> dict:
    settings: Settings = request.app.state.settings
    filename = file.filename or "document.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")

    max_bytes = settings.max_upload_mb * 1024 * 1024
    data = await file.read(max_bytes + 1)
    await file.close()
    if len(data) > max_bytes:
        raise HTTPException(
            status_code=413, detail=f"PDF exceeds the {settings.max_upload_mb} MB upload limit."
        )
    if not data.startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="File does not look like a PDF.")

    clause_list = _parse_clause_form(clauses, settings)
    document_id = f"doc_{hashlib.sha256(data).hexdigest()[:16]}"
    job = request.app.state.jobs.create(
        document_id=document_id, filename=filename, clauses=clause_list, payload=data
    )
    request.app.state.jobs.launch(
        job,
        run_upload_job(
            job,
            data,
            settings,
            request.app.state.store,
            request.app.state.cache,
        ),
    )
    return {"document_id": document_id, "job_id": job.id, "filename": filename}


@router.post("/documents/{document_id}/summarize", status_code=202)
async def summarize_document(document_id: str, payload: SummarizeRequest, request: Request) -> dict:
    settings: Settings = request.app.state.settings
    record = request.app.state.store.get(document_id)
    if record is None:
        raise HTTPException(
            status_code=404, detail="Document not found or session expired. Upload the PDF again."
        )
    try:
        clauses = _normalize_clauses(payload.clauses, settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not clauses:
        raise HTTPException(status_code=400, detail="Provide at least one non-empty clause.")

    job = request.app.state.jobs.create(
        document_id=document_id, filename=record.document.filename, clauses=clauses
    )
    request.app.state.jobs.launch(
        job,
        run_summarize_job(
            job,
            clauses,
            settings,
            request.app.state.store,
            request.app.state.cache,
        ),
    )
    return {"document_id": document_id, "job_id": job.id}


@router.get("/jobs/{job_id}")
async def job_snapshot(job_id: str, request: Request) -> dict:
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return job.snapshot().model_dump()


@router.get("/jobs/{job_id}/stream")
async def job_stream(
    job_id: str,
    request: Request,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
) -> StreamingResponse:
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")

    start = 0
    if last_event_id is not None:
        try:
            start = max(0, int(last_event_id) + 1)
        except ValueError:
            start = 0

    async def event_generator():
        index = start
        while True:
            if await request.is_disconnected():
                break
            events, closed = await job.wait_for_events(index, timeout=15.0)
            if not events:
                if closed:
                    break
                yield ": keep-alive\n\n"
                continue
            for event in events:
                payload = json.dumps(event, ensure_ascii=False)
                yield f"id: {index}\ndata: {payload}\n\n"
                index += 1
            if closed and index >= len(job.events):
                break

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/documents/{document_id}")
async def get_document(document_id: str, request: Request) -> dict:
    record = request.app.state.store.get(document_id)
    if record is None:
        raise HTTPException(
            status_code=404, detail="Document not found or session expired. Upload the PDF again."
        )
    return request.app.state.store.metadata(record)
