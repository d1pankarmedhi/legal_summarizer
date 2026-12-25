from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class PageText(BaseModel):
    number: int
    text: str
    method: Literal["text", "ocr", "empty"] = "text"


class Section(BaseModel):
    number: int | None = None
    heading: str
    text: str
    page_start: int
    page_end: int


class Chunk(BaseModel):
    id: str
    index: int
    section_index: int
    section_no: int | None = None
    heading: str
    text: str
    page_start: int
    page_end: int


class Citation(BaseModel):
    section_no: int | None = None
    heading: str
    page_start: int
    page_end: int
    score: float = 0.0


class ClauseResult(BaseModel):
    index: int
    clause: str
    summary: str = ""
    found: bool = True
    citations: list[Citation] = Field(default_factory=list)
    mode: str = "pending"
    cached: bool = False
    timings: dict[str, float] = Field(default_factory=dict)
    error: str | None = None


class SummarizeRequest(BaseModel):
    clauses: list[str] = Field(min_length=1)


class ExtractedDocument(BaseModel):
    id: str
    filename: str
    sha256: str
    page_count: int
    char_count: int
    sections: list[Section]
    chunks: list[Chunk]
    extraction: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    timings: dict[str, float] = Field(default_factory=dict)


class JobSnapshot(BaseModel):
    id: str
    document_id: str
    filename: str
    status: Literal["queued", "running", "done", "failed"]
    stage: str = "queued"
    clauses: list[ClauseResult] = Field(default_factory=list)
    document: dict[str, Any] | None = None
    error: str | None = None
    created_at: float
    finished_at: float | None = None
    timings: dict[str, float] = Field(default_factory=dict)
