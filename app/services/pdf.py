from __future__ import annotations

import re
import time

import pymupdf

from app.config import Settings
from app.models import PageText

MIN_TEXT_CHARS = 40
_PAGE_FOOTER_RE = re.compile(r"^\s*page\s+\d+\s*$", re.IGNORECASE)
_REPLACEMENT_CHAR_RE = re.compile("\ufffd")


def clean_text(text: str) -> str:
    if "\ufffd" in text:
        text = _REPLACEMENT_CHAR_RE.sub("", text)
    text = text.replace("\u00a0", " ").replace("\u00ad", "")
    lines: list[str] = []
    for raw in text.splitlines():
        line = re.sub(r"[ \t]+", " ", raw).rstrip()
        if _PAGE_FOOTER_RE.match(line):
            continue
        lines.append(line)
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_pages(data: bytes, settings: Settings) -> tuple[list[PageText], list[str], dict[str, float]]:
    started = time.perf_counter()
    warnings: list[str] = []
    pages: list[PageText] = []

    with pymupdf.open(stream=data, filetype="pdf") as doc:
        if doc.page_count == 0:
            raise ValueError("The PDF has no pages.")
        if doc.page_count > settings.max_pages:
            raise ValueError(f"PDF has {doc.page_count} pages; limit is {settings.max_pages}.")

        for page in doc:
            number = page.number + 1
            text = ""
            method = "empty"
            try:
                text = clean_text(page.get_text("text", sort=True))
                if len(text) >= MIN_TEXT_CHARS:
                    method = "text"
            except Exception as exc:  # pragma: no cover - defensive against malformed PDFs
                warnings.append(f"Page {number}: text extraction failed ({exc}).")
                text = ""

            if method != "text" and settings.ocr_fallback:
                try:
                    textpage = page.get_textpage_ocr(language="eng", dpi=200, full=True)
                    ocr_text = clean_text(page.get_text("text", textpage=textpage, sort=True))
                    if len(ocr_text) > len(text):
                        text = ocr_text
                        method = "ocr"
                    else:
                        warnings.append(f"Page {number}: OCR produced little text.")
                except Exception as exc:
                    warnings.append(
                        f"Page {number}: OCR unavailable or failed ({type(exc).__name__}); "
                        "page may contain only images."
                    )

            pages.append(PageText(number=number, text=text, method=method))

    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    return pages, warnings, {"extract_ms": elapsed_ms}
