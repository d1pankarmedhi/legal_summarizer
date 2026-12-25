from __future__ import annotations

import asyncio
import logging
import math
import re
from collections import Counter
from typing import TYPE_CHECKING

from app.config import Settings
from app.models import Chunk
from scripts.legacy_embeddings import vectorize_query

if TYPE_CHECKING:
    from app.services.documents import DocumentRecord

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[a-z0-9]+")

_STOPWORDS = frozenset(
    {
        "the", "a", "an", "of", "to", "in", "on", "for", "and", "or", "by", "with",
        "as", "is", "are", "was", "were", "be", "been", "being", "shall", "will",
        "would", "should", "may", "might", "must", "can", "could", "this", "that",
        "these", "those", "it", "its", "at", "from", "any", "all", "such", "under",
        "into", "herein", "hereunder", "hereof", "thereof", "therein", "not", "no",
        "if", "then", "than", "which", "who", "what", "when", "where", "how", "do",
        "does", "did", "has", "have", "had", "but", "so", "also", "other", "each",
        "per", "upon", "during", "within", "after", "before", "between", "including",
    }
)

_SYNONYM_GROUPS = [
    ["insurance", "insure", "insurer", "coverage", "policy", "policies"],
    ["indemnification", "indemnify", "indemnity", "indemnities", "damages", "liability", "liable"],
    ["termination", "terminate", "terminated", "terminating", "cancel", "cancellation", "cancelled", "early"],
    ["payment", "pay", "paid", "compensation", "compensate", "invoice", "invoices", "billing", "reimburse", "reimbursement", "fee", "fees"],
    ["confidentiality", "confidential", "nondisclosure", "disclosure", "proprietary", "secret"],
    ["governing", "law", "laws", "jurisdiction", "venue", "dispute", "disputes", "arbitration", "mediation"],
    ["assignment", "assign", "assigned", "nonassignment", "subcontract", "subcontracting", "subcontractor", "subconsultant"],
    ["safety", "osha", "hazard", "hazards", "safe"],
    ["audit", "audits", "records", "inspection", "inspect", "retain", "retention", "books"],
    ["license", "licenses", "licensing", "permit", "permits"],
    ["notice", "notices", "notification", "notify"],
    ["warranty", "warranties", "warrant", "warrants", "guarantee"],
    ["intellectual", "property", "copyright", "patent", "trademark", "work", "works", "product", "deliverable", "deliverables"],
    ["compliance", "comply", "regulation", "regulations", "statute", "laws", "federal", "state"],
    ["harassment", "discrimination", "equal", "employment", "workplace"],
]


def _stem(token: str) -> str:
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith(("sses", "xes", "zes", "ches", "shes")):
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        return token[:-1]
    return token


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(text.lower()):
        if raw in _STOPWORDS:
            continue
        token = _stem(raw)
        if len(token) > 1:
            tokens.append(token)
    return tokens


_SYNONYMS: dict[str, set[str]] = {}
for _group in _SYNONYM_GROUPS:
    _normalized = {_stem(word) for word in _group}
    for _word in _normalized:
        _SYNONYMS.setdefault(_word, set()).update(_normalized)


def expand_query(query: str) -> dict[str, float]:
    weights: dict[str, float] = {}
    for token in tokenize(query):
        weights.setdefault(token, 1.0)
    for token in list(weights):
        for synonym in _SYNONYMS.get(token, ()):
            if synonym not in weights:
                weights[synonym] = 0.55
    return weights


class BM25Index:
    def __init__(self, chunks: list[Chunk], k1: float = 1.5, b: float = 0.75) -> None:
        self.chunks = chunks
        self.k1 = k1
        self.b = b

        self.term_freqs: list[Counter[str]] = []
        self.doc_lens: list[int] = []
        df: Counter[str] = Counter()
        for chunk in chunks:
            tokens = tokenize(chunk.heading) * 2 + tokenize(chunk.text)
            counts = Counter(tokens)
            self.term_freqs.append(counts)
            self.doc_lens.append(len(tokens))
            df.update(counts.keys())

        self.doc_count = len(chunks)
        self.avg_doc_len = (sum(self.doc_lens) / self.doc_count) if self.doc_count else 0.0
        self.idf = {
            term: math.log(1 + (self.doc_count - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def search(self, query: str, top_k: int = 6) -> list[tuple[Chunk, float]]:
        if not self.chunks:
            return []
        query_weights = expand_query(query)
        if not query_weights:
            return []

        scored: list[tuple[int, float]] = []
        for index, counts in enumerate(self.term_freqs):
            doc_len = self.doc_lens[index] or 1
            norm = self.k1 * (1 - self.b + self.b * doc_len / (self.avg_doc_len or 1))
            score = 0.0
            for term, weight in query_weights.items():
                tf = counts.get(term, 0)
                if not tf:
                    continue
                idf = self.idf.get(term, 0.0)
                score += weight * idf * (tf * (self.k1 + 1)) / (tf + norm)
            if score > 0:
                scored.append((index, score))

        scored.sort(key=lambda item: item[1], reverse=True)
        return [(self.chunks[index], score) for index, score in scored[:top_k]]


def build_bm25_index(chunks: list[Chunk]) -> BM25Index:
    return BM25Index(chunks)


async def retrieve(
    record: DocumentRecord, query: str, settings: Settings
) -> list[tuple[Chunk, float]]:
    limit = settings.top_k
    index = record.index
    if not index.chunks:
        return []

    pool = max(limit * 2, 8)
    bm25_results = await asyncio.to_thread(index.search, query, pool)
    qdrant = getattr(record, "qdrant", None)
    if qdrant is None or not getattr(record, "collection", None):
        return bm25_results[:limit]

    query_vector = await vectorize_query(query, settings, record.vector_mode)
    if query_vector is None:
        return bm25_results[:limit]

    try:
        qdrant_results = await asyncio.to_thread(
            qdrant.search,
            record.collection,
            record.document.id,
            query_vector,
            pool,
        )
    except Exception as exc:
        logger.warning("Qdrant search failed; falling back to BM25 only: %s", exc)
        return bm25_results[:limit]

    if not qdrant_results:
        return bm25_results[:limit]

    if not bm25_results:
        # No lexical overlap at all: only keep semantic hits above the relevance floor
        # so unrelated clauses return "Clause Not Found" instead of hallucinated summaries.
        qdrant_results = [
            (chunk, score)
            for chunk, score in qdrant_results
            if score >= settings.qdrant_min_score
        ]
        if not qdrant_results:
            return []

    fused: dict[str, float] = {}
    chunks_by_id: dict[str, Chunk] = dict(getattr(record, "chunks_by_id", {}))
    k = 60.0
    for rank, (chunk, _score) in enumerate(bm25_results):
        fused[chunk.id] = fused.get(chunk.id, 0.0) + 1.0 / (k + rank + 1)
        chunks_by_id[chunk.id] = chunk
    for rank, (chunk, _score) in enumerate(qdrant_results):
        fused[chunk.id] = fused.get(chunk.id, 0.0) + 1.0 / (k + rank + 1)
        chunks_by_id[chunk.id] = chunk

    ranked = sorted(fused.items(), key=lambda item: item[1], reverse=True)
    return [(chunks_by_id[chunk_id], score) for chunk_id, score in ranked[:limit]]
