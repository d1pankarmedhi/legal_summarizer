from __future__ import annotations

import hashlib
import logging
import math
import re
from collections import Counter
from itertools import pairwise

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)

_BATCH_SIZE = 64
_WORD_RE = re.compile(r"[a-z0-9]+")


async def embed_texts(texts: list[str], settings: Settings) -> list[list[float]] | None:
    """Return embeddings from an OpenAI-compatible endpoint, or None when unavailable."""
    if not settings.embedding_model or not texts:
        return None

    base_url = (settings.embedding_base_url or settings.llm_base_url).rstrip("/")
    api_key = settings.embedding_api_key or settings.llm_api_key
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    vectors: list[list[float]] = []
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0)) as client:
            for start in range(0, len(texts), _BATCH_SIZE):
                batch = texts[start : start + _BATCH_SIZE]
                response = await client.post(
                    f"{base_url}/embeddings",
                    headers=headers,
                    json={"model": settings.embedding_model, "input": batch},
                )
                response.raise_for_status()
                items = sorted(response.json()["data"], key=lambda item: item["index"])
                vectors.extend(item["embedding"] for item in items)
    except Exception as exc:  # embeddings are an optional enhancement
        logger.warning("Embedding request failed, using local hashed vectors: %s", exc)
        return None

    if len(vectors) != len(texts):
        return None
    return vectors


def _hash_embed(text: str, dim: int) -> list[float]:
    """Deterministic hashed vector: lexically normalized unigrams + bigrams.

    Uses the same tokenizer and stopword/generic filtering as BM25 so hashed
    vectors are not dominated by boilerplate shared by every chunk. Term
    frequency is sublinear (1 + log tf) and bigrams carry reduced weight.
    """
    # Lazy import avoids an import cycle: retrieval imports this module.
    from app.services.retrieval import _GENERIC_QUERY_TERMS, tokenize

    vector = [0.0] * dim
    words = [word for word in tokenize(text) if word not in _GENERIC_QUERY_TERMS]
    if not words:
        return vector
    counts = Counter(words)
    features: list[tuple[str, float]] = [
        (f"w:{word}", 1.0 + math.log(count)) for word, count in counts.items()
    ]
    features.extend((f"b:{left}_{right}", 0.7) for left, right in pairwise(words))
    for feature, weight in features:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "little")
        index = value % dim
        sign = 1.0 if (value >> 63) & 1 else -1.0
        vector[index] += sign * weight
    norm = math.sqrt(sum(v * v for v in vector))
    if norm:
        vector = [v / norm for v in vector]
    return vector


def hash_embed_texts(texts: list[str], dim: int = 384) -> list[list[float]]:
    return [_hash_embed(text, dim) for text in texts]


def hash_mode(dim: int) -> str:
    return f"hash:{dim}"


async def vectorize(texts: list[str], settings: Settings) -> tuple[list[list[float]], str]:
    """Return (vectors, mode). Uses configured embeddings, else local hashed vectors."""
    if settings.embedding_model:
        vectors = await embed_texts(texts, settings)
        if vectors:
            return vectors, f"embed:{settings.embedding_model}"
    dim = settings.local_embedding_dim
    return hash_embed_texts(texts, dim), hash_mode(dim)


async def vectorize_query(query: str, settings: Settings, mode: str) -> list[float] | None:
    if mode.startswith("hash:"):
        try:
            dim = int(mode.split(":", 1)[1])
        except ValueError:
            return None
        return _hash_embed(query, dim)
    if mode.startswith("embed:"):
        vectors = await embed_texts([query], settings)
        return vectors[0] if vectors else None
    return None
