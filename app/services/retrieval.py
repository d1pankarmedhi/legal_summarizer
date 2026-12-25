from __future__ import annotations

import asyncio
import logging
import math
import re
from collections import Counter, defaultdict
from itertools import pairwise
from typing import TYPE_CHECKING

from app.config import Settings
from app.models import Chunk
from app.services.embeddings import vectorize_query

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
        "whether", "without", "please", "tell", "show", "find", "get", "need",
        "needs", "give", "gives", "giving", "given", "formal", "many", "much",
        "long", "last",
    }
)

# Words that commonly surround a clause request but rarely identify a contract
# section on their own. They are down-weighted when more specific terms exist.
_GENERIC_QUERY_TERMS = frozenset(
    {
        "clause", "clauses", "provision", "provisions", "section", "sections",
        "term", "terms", "requirement", "requirements", "obligation", "obligations",
        "right", "rights", "condition", "conditions", "detail", "details", "rule",
        "rules", "agreement", "contract", "document", "policy",
        "commission", "consultant",
    }
)

_SYNONYM_GROUPS = [
    ["insurance", "insure", "insurer", "coverage", "policy", "policies"],
    ["indemnification", "indemnify", "indemnity", "indemnities", "damages", "liability", "liable", "hold", "harmless", "exonerate"],
    ["termination", "terminate", "terminated", "terminating", "cancel", "cancellation", "cancelled", "early", "end", "ends", "ended", "ending"],
    ["payment", "pay", "paid", "compensation", "compensate", "invoice", "invoices", "billing", "reimburse", "reimbursement", "fee", "fees"],
    ["confidentiality", "confidential", "nondisclosure", "disclosure", "proprietary", "secret"],
    ["governing", "law", "laws", "jurisdiction", "venue", "dispute", "disputes", "disagreement", "disagreements", "arbitration", "mediation", "resolution", "resolve", "resolved"],
    ["assignment", "assign", "assigned", "nonassignment", "transfer", "transferred"],
    ["subcontract", "subcontracting", "subcontractor", "subcontractors", "subconsultant", "subconsultants", "hire", "hiring", "hired", "consent"],
    ["safety", "osha", "hazard", "hazards", "safe"],
    ["audit", "audits", "records", "record", "inspection", "inspect", "retain", "retention", "keep", "keeping", "books"],
    ["license", "licenses", "licensing", "permit", "permits"],
    ["notice", "notices", "notification", "notify"],
    ["warranty", "warranties", "warrant", "warrants", "guarantee"],
    ["intellectual", "property", "copyright", "patent", "trademark", "work", "works", "product", "deliverable", "deliverables", "own", "owns", "owned", "ownership", "material", "materials"],
    ["compliance", "comply", "regulation", "regulations", "statute", "laws", "federal", "state"],
    ["harassment", "discrimination", "equal", "employment", "workplace"],
    ["complete", "entire", "integration", "supersede", "supersedes", "superseded", "merger"],
    ["begin", "start", "commence", "effective", "term", "duration", "expire", "expiration"],
    ["party", "parties", "preamble", "recital", "recitals", "whereas"],
]

_SYNONYM_WEIGHT = 0.35
_GENERIC_WEIGHT = 0.35

_BM25_WEIGHT = 0.8
_QDRANT_WEIGHT = 0.2
_MAX_CHUNKS_PER_SECTION = 2
_HEADING_BOOST = 0.8


def _stem(token: str) -> str:
    if len(token) > 4 and token.endswith("ies"):
        token = token[:-3] + "y"
    elif len(token) > 4 and token.endswith(("sses", "xes", "zes", "ches", "shes")):
        token = token[:-2]
    elif len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        token = token[:-1]
    if len(token) > 7 and token.endswith("ing"):
        token = token[:-3]
    elif len(token) > 7 and token.endswith("ctor"):
        token = token[:-2]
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


def _base_query_weights(query: str) -> dict[str, float]:
    tokens = tokenize(query)
    if not tokens:
        return {}
    weights: dict[str, float] = {}
    for token in tokens:
        weights.setdefault(token, 1.0)
    generic = [token for token in weights if token in _GENERIC_QUERY_TERMS]
    if generic and len(generic) < len(weights):
        for token in generic:
            weights[token] = _GENERIC_WEIGHT
    return weights


def expand_query(query: str) -> dict[str, float]:
    base = _base_query_weights(query)
    weights = dict(base)
    for token, base_weight in base.items():
        for synonym in _SYNONYMS.get(token, ()):
            if synonym not in weights:
                weights[synonym] = round(_SYNONYM_WEIGHT * base_weight, 3)
    return weights


class BM25Index:
    """In-process BM25 over chunk text with field, phrase, and coverage boosts.

    The base BM25 score is field-weighted with heading terms duplicated, then
    combined with lexical query coverage, a heading-field boost, and an exact
    phrase/heading bonus. Query expansion uses a small curated legal synonym
    map at reduced weight so original request words dominate.
    """

    def __init__(self, chunks: list[Chunk], k1: float = 1.5, b: float = 0.75) -> None:
        self.chunks = chunks
        self.k1 = k1
        self.b = b

        self.term_freqs: list[Counter[str]] = []
        self.doc_lens: list[int] = []
        self.token_sets: list[set[str]] = []
        self.heading_tokens: list[set[str]] = []
        self.heading_norms: list[str] = []
        self.full_norms: list[str] = []
        df: Counter[str] = Counter()
        for chunk in chunks:
            heading_tokens = tokenize(chunk.heading)
            body_tokens = tokenize(chunk.text)
            tokens = heading_tokens * 2 + body_tokens
            counts = Counter(tokens)
            self.term_freqs.append(counts)
            self.doc_lens.append(len(tokens))
            self.heading_tokens.append(set(heading_tokens))
            self.token_sets.append(set(tokens))
            self.heading_norms.append(" ".join(heading_tokens))
            self.full_norms.append(" ".join(heading_tokens + body_tokens))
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
        raw_tokens = tokenize(query)
        weights = expand_query(query)
        if not weights:
            return []

        base_weights = _base_query_weights(query)
        total_base = sum(base_weights.values()) or 1.0
        raw_phrase = " ".join(raw_tokens)
        raw_phrase_padded = f" {raw_phrase} " if len(raw_tokens) >= 2 else ""
        raw_idfs = [self.idf.get(token, 0.0) for token in raw_tokens if token in self.idf]
        phrase_idf = (sum(raw_idfs) / len(raw_idfs)) if raw_idfs else 0.0

        scored: list[tuple[int, float]] = []
        for index, counts in enumerate(self.term_freqs):
            doc_len = self.doc_lens[index] or 1
            norm = self.k1 * (1 - self.b + self.b * doc_len / (self.avg_doc_len or 1))
            score = 0.0
            for term, weight in weights.items():
                tf = counts.get(term, 0)
                if not tf:
                    continue
                idf = self.idf.get(term, 0.0)
                score += weight * idf * (tf * (self.k1 + 1)) / (tf + norm)
            if score <= 0:
                continue

            token_set = self.token_sets[index]
            matched_base = sum(
                weight for term, weight in base_weights.items() if term in token_set
            )
            coverage = matched_base / total_base
            score *= 0.85 + 0.30 * coverage

            heading_tokens = self.heading_tokens[index]
            heading_boost = sum(
                weight * self.idf.get(term, 0.0) * _HEADING_BOOST
                for term, weight in weights.items()
                if term in heading_tokens
            )
            score += heading_boost

            heading_norm = self.heading_norms[index]
            full_norm = self.full_norms[index]
            if len(raw_tokens) >= 2 and raw_phrase_padded:
                if raw_phrase_padded in f" {heading_norm} ":
                    score += 2.0 * phrase_idf
                elif raw_phrase_padded in f" {full_norm} ":
                    score += 1.0 * phrase_idf
                else:
                    bigram_bonus = 0.0
                    for left, right in pairwise(raw_tokens):
                        pair = f" {left} {right} "
                        pair_idf = (
                            self.idf.get(left, 0.0) + self.idf.get(right, 0.0)
                        ) / 2.0
                        if pair in f" {heading_norm} ":
                            bigram_bonus += 0.75 * pair_idf
                        elif pair in f" {full_norm} ":
                            bigram_bonus += 0.4 * pair_idf
                    score += bigram_bonus
            elif len(raw_tokens) == 1 and raw_tokens[0] in heading_tokens:
                score += 1.2 * self.idf.get(raw_tokens[0], 0.0)

            scored.append((index, score))

        scored.sort(key=lambda item: item[1], reverse=True)
        return [(self.chunks[index], score) for index, score in scored[:top_k]]


def build_bm25_index(chunks: list[Chunk]) -> BM25Index:
    return BM25Index(chunks)


def _diversify(ranked: list[tuple[Chunk, float]], limit: int) -> list[tuple[Chunk, float]]:
    """Rank by each section's best chunk and cap chunks per section.

    Large sections produce several chunks. Rules are ranked by the strongest
    chunk per section, then the per-section cap stops one long section from
    consuming every retrieval slot.
    """
    by_section: dict[int, list[tuple[Chunk, float]]] = defaultdict(list)
    for chunk, score in ranked:
        by_section[chunk.section_index].append((chunk, score))

    section_scores: dict[int, float] = {}
    for section_index, items in by_section.items():
        items.sort(key=lambda item: item[1], reverse=True)
        section_scores[section_index] = items[0][1]

    ordered_sections = sorted(
        by_section, key=lambda section_index: section_scores[section_index], reverse=True
    )
    output: list[tuple[Chunk, float]] = []
    for section_index in ordered_sections:
        for chunk, score in by_section[section_index][:_MAX_CHUNKS_PER_SECTION]:
            output.append((chunk, score))
            if len(output) >= limit:
                return output
    return output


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
        return _diversify(bm25_results, limit)

    query_vector = await vectorize_query(query, settings, record.vector_mode)
    if query_vector is None:
        return _diversify(bm25_results, limit)

    try:
        raw_qdrant_results = await asyncio.to_thread(
            qdrant.search,
            record.collection,
            record.document.id,
            query_vector,
            pool,
        )
    except Exception as exc:
        logger.warning("Qdrant search failed; falling back to BM25 only: %s", exc)
        return _diversify(bm25_results, limit)

    # Apply the relevance floor consistently before fusion. Hashed local vectors
    # and remote embeddings share the floor setting; hits below it are noise and
    # must not displace lexical matches.
    qdrant_results = [
        (chunk, score)
        for chunk, score in raw_qdrant_results
        if score >= settings.qdrant_min_score
    ]

    if not bm25_results and not qdrant_results:
        return []
    if not bm25_results:
        return _diversify(qdrant_results, limit)

    # Score-aware convex fusion: BM25 is normalized by the best lexical score
    # for this query, Qdrant keeps cosine similarity on a 0..1 scale. Unlike
    # pure rank fusion, a large lexical lead is not erased by weak noisy dense
    # hits, while dense scores above the floor can still reorder close matches.
    fused: dict[str, float] = {}
    chunks_by_id: dict[str, Chunk] = dict(getattr(record, "chunks_by_id", {}))
    bm25_max = max((score for _chunk, score in bm25_results), default=0.0)
    if bm25_max > 0:
        for chunk, score in bm25_results:
            fused[chunk.id] = fused.get(chunk.id, 0.0) + _BM25_WEIGHT * (score / bm25_max)
            chunks_by_id[chunk.id] = chunk
    for chunk, score in qdrant_results:
        fused[chunk.id] = fused.get(chunk.id, 0.0) + _QDRANT_WEIGHT * max(score, 0.0)
        chunks_by_id[chunk.id] = chunk

    ranked = [
        (chunks_by_id[chunk_id], score)
        for chunk_id, score in sorted(fused.items(), key=lambda item: item[1], reverse=True)
    ]
    return _diversify(ranked, limit)
