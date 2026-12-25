from __future__ import annotations

import re

from app.models import Chunk, Section

_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?;])\s+(?=[A-Z0-9(\u00a7\"'])")
_PARAGRAPH_BREAK_RE = re.compile(r"\n\s*\n")
_WHITESPACE_RE = re.compile(r"\s+")


def _normalize_paragraph(paragraph: str) -> str:
    return _WHITESPACE_RE.sub(" ", paragraph).strip()


def _sentences(paragraph: str) -> list[str]:
    return [part.strip() for part in _SENTENCE_BOUNDARY_RE.split(paragraph) if part.strip()]


def _overlap_tail(text: str, overlap: int) -> str:
    if overlap <= 0 or len(text) <= overlap:
        return ""
    tail = text[-overlap:]
    space = tail.find(" ")
    if space != -1 and space < len(tail) - 1:
        tail = tail[space + 1 :]
    return tail.strip()


def _hard_split(text: str, chunk_size: int, overlap: int) -> list[str]:
    windows: list[str] = []
    step = max(chunk_size - overlap, chunk_size // 2, 1)
    start = 0
    while start < len(text):
        piece = text[start : start + chunk_size].strip()
        if piece:
            windows.append(piece)
        if start + chunk_size >= len(text):
            break
        start += step
    return windows


def chunk_section(
    section: Section, section_index: int, chunk_size: int, overlap: int
) -> list[Chunk]:
    normalized = _PARAGRAPH_BREAK_RE.split(section.text)
    units: list[str] = []
    for paragraph in normalized:
        clean = _normalize_paragraph(paragraph)
        if not clean:
            continue
        units.extend(_sentences(clean))

    pieces: list[str] = []
    current = ""

    def flush() -> None:
        nonlocal current
        if current.strip():
            pieces.append(current.strip())
        current = ""

    for unit in units:
        if len(unit) > chunk_size:
            flush()
            pieces.extend(_hard_split(unit, chunk_size, overlap))
            continue
        if current and len(current) + 1 + len(unit) > chunk_size:
            flush()
            current = _overlap_tail(pieces[-1], overlap) if pieces else ""
        current = f"{current} {unit}".strip()

    flush()

    chunks: list[Chunk] = []
    for piece in pieces:
        if not piece.strip():
            continue
        chunks.append(
            Chunk(
                id="pending",
                index=0,
                section_index=section_index,
                section_no=section.number,
                heading=section.heading,
                text=piece.strip(),
                page_start=section.page_start,
                page_end=section.page_end,
            )
        )
    return chunks


def build_chunks(
    doc_id: str,
    sections: list[Section],
    chunk_size: int = 1200,
    overlap: int = 150,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    offset = 0
    for section_index, section in enumerate(sections):
        section_chunks = chunk_section(section, section_index, chunk_size, overlap)
        for local_index, chunk in enumerate(section_chunks):
            chunk.index = offset + local_index
            chunk.id = f"{doc_id}-c{chunk.index}"
        chunks.extend(section_chunks)
        offset += len(section_chunks)
    return chunks
