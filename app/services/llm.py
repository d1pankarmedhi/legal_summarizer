from __future__ import annotations

import asyncio
import json
import logging
import math
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx

from app.config import Settings
from app.models import Chunk
from app.services.retrieval import expand_query, tokenize

logger = logging.getLogger(__name__)

NOT_FOUND = "Clause Not Found"
_SENTENCE_RE = re.compile(r"(?<=[.!?;])\s+")

SYSTEM_PROMPT = (
    "You are a contract analyst who explains legal clauses in plain English. "
    "Use ONLY the provided document context. Do not invent facts, numbers, dates, or obligations. "
    "If the context does not address the requested clause, reply exactly 'Clause Not Found'."
)


@dataclass
class ProviderInfo:
    name: str  # openai | ollama | extractive
    model: str
    base_url: str = ""
    api_key: str = ""


async def _ollama_available(settings: Settings) -> bool:
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(1.0, connect=0.5)) as client:
            response = await client.get(f"{settings.ollama_base_url.rstrip('/')}/api/tags")
            return response.status_code == 200
    except Exception:
        return False


async def resolve_provider(settings: Settings) -> ProviderInfo:
    choice = settings.llm_provider
    if choice == "extractive":
        return ProviderInfo(name="extractive", model="extractive")

    if choice == "openai":
        return ProviderInfo(
            name="openai",
            model=settings.llm_model,
            base_url=settings.llm_base_url.rstrip("/"),
            api_key=settings.llm_api_key or "",
        )
    if choice == "ollama":
        return ProviderInfo(
            name="ollama",
            model=settings.ollama_model,
            base_url=f"{settings.ollama_base_url.rstrip('/')}/v1",
            api_key="ollama",
        )

    # auto
    if settings.llm_api_key or settings.llm_base_url.rstrip("/") != "https://api.openai.com/v1":
        return ProviderInfo(
            name="openai",
            model=settings.llm_model,
            base_url=settings.llm_base_url.rstrip("/"),
            api_key=settings.llm_api_key or "",
        )
    if await _ollama_available(settings):
        return ProviderInfo(
            name="ollama",
            model=settings.ollama_model,
            base_url=f"{settings.ollama_base_url.rstrip('/')}/v1",
            api_key="ollama",
        )
    return ProviderInfo(name="extractive", model="extractive")


def build_context(chunks: list[Chunk], max_chars: int = 14000) -> str:
    blocks: list[str] = []
    used = 0
    for number, chunk in enumerate(chunks, start=1):
        section_label = f"Section {chunk.section_no}" if chunk.section_no else "Section"
        pages = (
            f"page {chunk.page_start}"
            if chunk.page_start == chunk.page_end
            else f"pages {chunk.page_start}-{chunk.page_end}"
        )
        header = f"[Source {number} | {section_label} — {chunk.heading} | {pages}]"
        block = f"{header}\n{chunk.text}"
        separator = 2 if blocks else 0
        if used + separator + len(block) <= max_chars:
            blocks.append(block)
            used += separator + len(block)
            continue
        remaining = max_chars - used - separator - len(header) - 2
        if remaining >= 200:
            blocks.append(f"{header}\n{chunk.text[:remaining].rstrip()} … [truncated]")
        elif blocks:
            blocks[-1] = blocks[-1] + "\n… [context truncated]"
        break
    return "\n\n".join(blocks)


def build_messages(clause: str, chunks: list[Chunk]) -> list[dict[str, str]]:
    context = build_context(chunks)
    user_prompt = (
        f"Clause to summarize: {clause}\n\n"
        f"Document context:\n{context}\n\n"
        "Write one concise paragraph (2-4 sentences) that summarizes what this contract says "
        "about the clause, including key obligations, deadlines, or amounts where present. "
        "Do not include citations — they are attached separately. "
        "If the context does not address this clause, reply exactly 'Clause Not Found'."
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]


def _extractive_summary(clause: str, chunks: list[Chunk]) -> str:
    query_weights = expand_query(clause)
    if not query_weights or not chunks:
        return NOT_FOUND

    candidates: list[tuple[float, int, int, str]] = []
    order = 0
    for chunk in chunks:
        for sentence in _SENTENCE_RE.split(chunk.text):
            sentence = sentence.strip()
            if len(sentence) < 25:
                continue
            tokens = tokenize(sentence)
            if not tokens:
                continue
            score = sum(query_weights.get(token, 0.0) for token in set(tokens))
            score /= math.sqrt(len(tokens))
            if score > 0:
                candidates.append((score, order, len(sentence), sentence))
            order += 1

    if not candidates:
        return NOT_FOUND

    top = sorted(candidates, key=lambda item: item[0], reverse=True)[:3]
    top.sort(key=lambda item: item[1])
    summary = " ".join(item[3] for item in top)
    summary = re.sub(r"\s+", " ", summary).strip()
    if len(summary) > 800:
        summary = summary[:797].rsplit(" ", 1)[0] + "..."
    return summary or NOT_FOUND


async def _stream_openai_compatible(
    provider: ProviderInfo, clause: str, chunks: list[Chunk], settings: Settings
) -> AsyncIterator[str]:
    url = f"{provider.base_url}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if provider.api_key:
        headers["Authorization"] = f"Bearer {provider.api_key}"
    payload = {
        "model": provider.model,
        "messages": build_messages(clause, chunks),
        "stream": True,
        "temperature": 0,
        "max_tokens": settings.llm_max_tokens,
    }
    if provider.name == "ollama":
        # Ollama's OpenAI-compatible endpoint understands this to skip thinking traces.
        payload["reasoning_effort"] = settings.ollama_reasoning_effort
    timeout = httpx.Timeout(settings.llm_timeout_seconds, connect=8.0)

    for attempt in range(2):
        yielded = False
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream("POST", url, json=payload, headers=headers) as response:
                    if response.status_code >= 400:
                        body = (await response.aread()).decode("utf-8", errors="replace")
                        raise RuntimeError(
                            f"LLM request failed ({response.status_code}): {body[:300]}"
                        )
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if not data or data == "[DONE]":
                            continue
                        try:
                            event = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        choices = event.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}
                        content = delta.get("content")
                        if content:
                            yielded = True
                            yield content
            if not yielded:
                raise RuntimeError("LLM returned an empty response.")
            return
        except Exception:
            if yielded or attempt == 1:
                raise
            logger.warning("LLM stream failed before first token; retrying once")
            await asyncio.sleep(0.8)


async def _filter_think(stream: AsyncIterator[str]) -> AsyncIterator[str]:
    """Drop inline  thinking...</think> blocks that some local models emit in content."""
    open_tag = "<" + "think>"
    close_tag = "</" + "think>"
    buffer = ""
    in_think = False
    async for chunk in stream:
        buffer += chunk
        while buffer:
            if in_think:
                end = buffer.find(close_tag)
                if end == -1:
                    buffer = buffer[-(len(close_tag) - 1) :] if len(buffer) >= len(close_tag) else buffer
                    break
                buffer = buffer[end + len(close_tag) :]
                in_think = False
            else:
                start = buffer.find(open_tag)
                if start == -1:
                    keep = len(open_tag) - 1
                    safe = len(buffer) - keep
                    if safe > 0:
                        emitted, buffer = buffer[:safe], buffer[safe:]
                        if emitted:
                            yield emitted
                    break
                if start > 0:
                    emitted = buffer[:start]
                    buffer = buffer[start + len(open_tag) :]
                    in_think = True
                    if emitted:
                        yield emitted
                else:
                    buffer = buffer[len(open_tag) :]
                    in_think = True
    if buffer and not in_think:
        yield buffer


async def stream_summary(
    provider: ProviderInfo, clause: str, chunks: list[Chunk], settings: Settings
) -> AsyncIterator[str]:
    if provider.name == "extractive":
        text = _extractive_summary(clause, chunks)
        for start in range(0, len(text), 120):
            yield text[start : start + 120]
            await asyncio.sleep(0)
        return

    async for token in _filter_think(
        _stream_openai_compatible(provider, clause, chunks, settings)
    ):
        yield token
