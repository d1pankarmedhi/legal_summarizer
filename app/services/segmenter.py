from __future__ import annotations

import re

from app.models import PageText, Section

_NUMBERED_LINE_RE = re.compile(r"^(\d{1,2})\.\s+(\S.*)$")
_HEADING_TAIL_RE = re.compile(r"^([A-Z][A-Z0-9 ,&'()/\-]{2,60}?)(?=\s+[a-z(])")
_HEURISTIC_HEADING_RE = re.compile(
    r"^(?:ARTICLE|SECTION|EXHIBIT|SCHEDULE|ANNEX)\s+[A-Z0-9IVXLC]+"
    r"|^\d{1,2}\.\s+[A-Z][A-Z0-9 ,&'()/\-]{2,}$"
)


def _looks_like_heading(candidate: str) -> bool:
    candidate = candidate.strip()
    if not (2 <= len(candidate) <= 90):
        return False
    letters = [c for c in candidate if c.isalpha()]
    if len(letters) < 2:
        return False
    if candidate != candidate.upper():
        return False
    return len(candidate.split()) <= 10


def _clean_heading(heading: str) -> str:
    heading = re.sub(r"\s+", " ", heading).strip()
    return heading.strip(" .:;-")


def _parse_heading(rest: str) -> tuple[str, str] | None:
    rest = rest.strip()
    for match in re.finditer(r"\.", rest):
        candidate = rest[: match.start()].strip()
        if _looks_like_heading(candidate):
            heading = _clean_heading(candidate)
            if heading:
                return heading, rest[match.end() :].strip()
    if _looks_like_heading(rest):
        return _clean_heading(rest), ""
    match = _HEADING_TAIL_RE.match(rest)
    if match and _looks_like_heading(match.group(1)):
        heading = _clean_heading(match.group(1))
        if heading:
            return heading, rest[match.end() :].strip()
    return None


def _join_lines(lines: list[str]) -> str:
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _split_sequential(pages: list[PageText]) -> list[Section]:
    sections: list[Section] = []
    preamble: list[str] = []
    preamble_pages: list[int] = []
    current_no: int | None = None
    current_heading = ""
    current_start_page = 0
    current_end_page = 0
    current_lines: list[str] = []

    def flush() -> None:
        nonlocal current_lines
        if current_no is None:
            return
        body = _join_lines(current_lines)
        if body or current_heading:
            sections.append(
                Section(
                    number=current_no,
                    heading=current_heading or f"Section {current_no}",
                    text=body,
                    page_start=current_start_page,
                    page_end=current_end_page,
                )
            )
        current_lines = []

    expected = 1
    for page in pages:
        for raw in page.text.splitlines():
            stripped = raw.strip()
            if not stripped:
                target = current_lines if current_no is not None else preamble
                if target and target[-1] != "":
                    target.append("")
                continue

            if current_no is None and not preamble_pages:
                preamble_pages.append(page.number)

            match = _NUMBERED_LINE_RE.match(stripped)
            if match and int(match.group(1)) == expected:
                parsed = _parse_heading(match.group(2))
                if parsed is not None:
                    flush()
                    current_no = expected
                    current_heading, remainder = parsed
                    current_start_page = page.number
                    current_end_page = page.number
                    current_lines = [remainder] if remainder else []
                    expected += 1
                    continue

            if current_no is not None:
                current_end_page = page.number
                current_lines.append(stripped)
            else:
                preamble.append(stripped)
                preamble_pages.append(page.number)

    flush()

    if not sections:
        return []

    result: list[Section] = []
    preamble_text = _join_lines(preamble)
    if preamble_text:
        result.append(
            Section(
                number=None,
                heading="Preamble",
                text=preamble_text,
                page_start=min(preamble_pages) if preamble_pages else 1,
                page_end=max(preamble_pages) if preamble_pages else 1,
            )
        )
    result.extend(sections)
    return result


def _split_heuristic(pages: list[PageText]) -> list[Section]:
    sections: list[Section] = []
    preamble: list[str] = []
    preamble_pages: list[int] = []
    current_heading: str | None = None
    current_lines: list[str] = []
    current_start = 1
    current_end = 1

    def flush() -> None:
        nonlocal current_lines
        if current_heading is None:
            return
        sections.append(
            Section(
                number=None,
                heading=current_heading,
                text=_join_lines(current_lines),
                page_start=current_start,
                page_end=current_end,
            )
        )
        current_lines = []

    for page in pages:
        for raw in page.text.splitlines():
            stripped = raw.strip()
            if not stripped:
                target = current_lines if current_heading is not None else preamble
                if target and target[-1] != "":
                    target.append("")
                continue

            is_heading = (
                _HEURISTIC_HEADING_RE.match(stripped) is not None
                or (
                    _looks_like_heading(stripped)
                    and len(stripped.split()) >= 2
                    and not stripped.endswith((",", ";", "and", "or", "the", "of"))
                )
            )
            if is_heading:
                flush()
                current_heading = _clean_heading(re.sub(r"^\d+\.\s*", "", stripped)) or stripped
                current_start = page.number
                current_end = page.number
                current_lines = []
                continue

            if current_heading is not None:
                current_end = page.number
                current_lines.append(stripped)
            else:
                preamble.append(stripped)
                preamble_pages.append(page.number)

    flush()

    result: list[Section] = []
    preamble_text = _join_lines(preamble)
    if preamble_text:
        result.append(
            Section(
                number=None,
                heading="Preamble",
                text=preamble_text,
                page_start=min(preamble_pages) if preamble_pages else 1,
                page_end=max(preamble_pages) if preamble_pages else 1,
            )
        )
    result.extend(sections)
    return result


def segment_pages(pages: list[PageText]) -> list[Section]:
    sequential = _split_sequential(pages)
    if len(sequential) >= 3:
        return sequential

    heuristic = _split_heuristic(pages)
    if heuristic:
        return heuristic
    if sequential:
        return sequential

    text = _join_lines([page.text for page in pages if page.text])
    numbered = [page.number for page in pages if page.text]
    return [
        Section(
            number=None,
            heading="Document",
            text=text,
            page_start=min(numbered) if numbered else 1,
            page_end=max(numbered) if numbered else 1,
        )
    ]
