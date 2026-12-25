# ruff: noqa: E402, I001
from __future__ import annotations

import asyncio
import json
import math
import statistics
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.services.cache import Cache
from app.services.documents import DocumentStore
from app.services.qdrant_store import QdrantStore
from app.services import retrieval as v2_retrieval
from scripts import legacy_embeddings, legacy_retrieval

SAMPLE_PDF = ROOT / "data" / "sample-contract.pdf"
TOP_K = 6

# Gold labels are section numbers for the bundled sample contract; 0 = Preamble.
QUERIES: list[dict] = []


def add(query: str, gold: list[int], kind: str) -> None:
    QUERIES.append({"query": query, "gold": gold, "kind": kind})


# Title-aligned clauses (one per numbered section + preamble)
TITLE_QUERIES = [
    ("parties to the agreement", [0]),
    ("duties", [1]),
    ("compensation", [2]),
    ("term", [3]),
    ("early termination", [4]),
    ("indemnification", [5]),
    ("insurance", [6]),
    ("federal, state and local laws", [7]),
    ("equal employment opportunity", [8]),
    ("harassment", [9]),
    ("licenses", [10]),
    ("independent consultant status", [11]),
    ("retention and audit of records", [12]),
    ("inspection of work", [13]),
    ("acknowledgment", [14]),
    ("work products", [15]),
    ("safety", [16]),
    ("modification of agreement", [17]),
    ("disputes", [18]),
    ("audit review procedures", [19]),
    ("subcontracting", [20]),
    ("nonassignment", [21]),
    ("rebates, kickbacks or other unlawful consideration", [22]),
    ("notification", [23]),
    ("complete agreement", [24]),
]
for q, gold in TITLE_QUERIES:
    add(q, gold, "title")

# Paraphrased / natural-language requests that avoid most heading words.
PARAPHRASE_QUERIES = [
    ("how much will the consultant be paid", [2]),
    ("how are invoices paid", [2]),
    ("when does the contract begin and how long does it last", [3]),
    ("can the commission cancel the contract before it ends", [4]),
    ("hold harmless", [5]),
    ("what insurance must the consultant maintain", [6]),
    ("workplace harassment and discrimination policy", [8, 9]),
    ("keeping records for inspection", [12, 13]),
    ("hiring subcontractors without consent", [20]),
    ("who owns material produced under the agreement", [15]),
    ("how disagreements are resolved", [18]),
    ("how to give formal notice", [23]),
    ("entire agreement supersedes prior understandings", [24]),
]
for q, gold in PARAPHRASE_QUERIES:
    add(q, gold, "paraphrase")

# Out-of-scope clauses: healthy pipeline should return no chunks.
NEGATIVE_QUERIES = [
    "quantum entanglement",
    "cryptocurrency mining rights",
    "stock option vesting",
    "environmental carbon credits",
    "export control sanctions",
    "foreign intelligence surveillance",
    "bankruptcy liquidation preference",
    "force majeure pandemic",
    "visa sponsorship",
    "software bug bounty",
    "maritime salvage award",
    "spacecraft launch liability",
]
for q in NEGATIVE_QUERIES:
    add(q, [], "negative")


def section_key(chunk) -> int:
    return 0 if chunk.section_no is None else chunk.section_no


def ranked_sections(results: list[tuple]) -> list[int]:
    seen: list[int] = []
    for chunk, _score in results:
        key = section_key(chunk)
        if key not in seen:
            seen.append(key)
    return seen


def metrics_for(gold: list[int], results: list[tuple], k: int = TOP_K) -> dict:
    sections = ranked_sections(results)[:k]
    if not gold:
        return {"recall": 0.0, "mrr": 0.0, "ndcg": 0.0, "hit1": 0.0, "false_found": 1.0 if results else 0.0}
    hits = [1 if section in gold else 0 for section in sections]
    recall = sum(1 for section in gold if section in sections) / len(gold)
    mrr = 0.0
    for rank, section in enumerate(sections, start=1):
        if section in gold:
            mrr = 1.0 / rank
            break
    dcg = sum(hit / math.log2(rank + 1) for rank, hit in enumerate(hits, start=1))
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, min(len(gold), k) + 1))
    ndcg = dcg / idcg if idcg else 0.0
    hit1 = 1.0 if sections and sections[0] in gold else 0.0
    return {"recall": recall, "mrr": mrr, "ndcg": ndcg, "hit1": hit1, "false_found": 0.0}


async def evaluate_method(name: str, fn, warm: bool = True) -> dict:
    if warm:
        await fn(QUERIES[0]["query"])
    rows = []
    latencies = []
    for item in QUERIES:
        started = time.perf_counter()
        results = await fn(item["query"])
        latencies.append((time.perf_counter() - started) * 1000.0)
        rows.append({"query": item["query"], "kind": item["kind"], "gold": item["gold"], **metrics_for(item["gold"], results), "sections": ranked_sections(results)[:TOP_K]})
    pos = [r for r in rows if r["kind"] != "negative"]
    neg = [r for r in rows if r["kind"] == "negative"]
    by_kind = {}
    for kind in ("title", "paraphrase"):
        subset = [r for r in rows if r["kind"] == kind]
        by_kind[kind] = {
            "recall": statistics.mean(r["recall"] for r in subset),
            "mrr": statistics.mean(r["mrr"] for r in subset),
            "ndcg": statistics.mean(r["ndcg"] for r in subset),
            "hit1": statistics.mean(r["hit1"] for r in subset),
        }
    lat_sorted = sorted(latencies)
    return {
        "name": name,
        "overall": {
            "recall@6": statistics.mean(r["recall"] for r in pos),
            "mrr@6": statistics.mean(r["mrr"] for r in pos),
            "ndcg@6": statistics.mean(r["ndcg"] for r in pos),
            "hit@1": statistics.mean(r["hit1"] for r in pos),
            "not_found_rate": statistics.mean(1.0 - r["false_found"] for r in neg),
            "false_found_rate": statistics.mean(r["false_found"] for r in neg),
            "latency_median_ms": statistics.median(latencies),
            "latency_p95_ms": lat_sorted[min(len(lat_sorted) - 1, int(0.95 * len(lat_sorted)))],
        },
        "by_kind": by_kind,
        "rows": rows,
    }


async def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        settings = Settings(
            cache_dir=tmp_path / "cache",
            use_cache=False,
            llm_provider="extractive",
            embedding_model=None,
            qdrant_url=None,
            ocr_fallback=False,
            top_k=TOP_K,
        )
        cache = Cache(settings)
        qdrant = QdrantStore(settings)
        store = DocumentStore(settings, cache, qdrant)
        record = await store.ingest(SAMPLE_PDF.read_bytes(), SAMPLE_PDF.name)
        doc_id = record.document.id
        chunks = record.document.chunks

        # Frozen legacy snapshot vectors/collection (hash:384).
        legacy_vectors, legacy_mode = await legacy_embeddings.vectorize(
            [f"{chunk.heading}\n{chunk.text}" for chunk in chunks], settings
        )
        legacy_dim = len(legacy_vectors[0])
        legacy_collection = f"eval_legacy_{legacy_dim}"
        qdrant.ensure_collection(legacy_dim)
        # ensure_collection uses the configured prefix; create the legacy collection name too.
        from qdrant_client.http import models as qmodels
        client = qdrant._get_client()
        if not client.collection_exists(legacy_collection):
            client.create_collection(
                collection_name=legacy_collection,
                vectors_config=qmodels.VectorParams(size=legacy_dim, distance=qmodels.Distance.COSINE),
            )
        qdrant.upsert_chunks(legacy_collection, doc_id, chunks, legacy_vectors)
        legacy_index = legacy_retrieval.build_bm25_index(chunks)
        legacy_record = SimpleNamespace(
            document=record.document,
            index=legacy_index,
            chunks_by_id=record.chunks_by_id,
            qdrant=qdrant,
            collection=legacy_collection,
            vector_mode=legacy_mode,
        )

        async def legacy_bm25(query: str):
            return await asyncio.to_thread(legacy_index.search, query, TOP_K)

        async def legacy_dense(query: str):
            vector = legacy_embeddings._hash_embed(query, legacy_dim)
            hits = await asyncio.to_thread(qdrant.search, legacy_collection, doc_id, vector, TOP_K * 2)
            return [(c, s) for c, s in hits if s >= settings.qdrant_min_score][:TOP_K]

        async def legacy_hybrid(query: str):
            return await legacy_retrieval.retrieve(legacy_record, query, settings)

        async def v2_hybrid(query: str):
            return await v2_retrieval.retrieve(record, query, settings)

        async def v2_dense(query: str):
            from app.services.embeddings import vectorize_query

            vector = await vectorize_query(query, settings, record.vector_mode)
            if vector is None:
                return []
            hits = await asyncio.to_thread(qdrant.search, record.collection, doc_id, vector, TOP_K * 2)
            hits = [(c, s) for c, s in hits if s >= settings.qdrant_min_score][:TOP_K]
            return hits

        methods = [
            await evaluate_method("BM25 only (legacy)", legacy_bm25),
            await evaluate_method("Qdrant hashed only (old)", legacy_dense),
            await evaluate_method("Legacy hybrid RRF", legacy_hybrid),
            await evaluate_method("Qdrant hashed only (v2)", v2_dense),
            await evaluate_method("Improved hybrid (v2)", v2_hybrid),
        ]

        # Print compact markdown table and store full JSON for inspection.
        print("Queries:", len(QUERIES), "(25 title, 13 paraphrase, 12 negative); top_k =", TOP_K)
        print()
        header = "| Method | Recall@6 | MRR@6 | nDCG@6 | Hit@1 | Not-found rate | p50 ms | p95 ms |"
        print(header)
        print("|---|---:|---:|---:|---:|---:|---:|---:|")
        for m in methods:
            o = m["overall"]
            print(
                f"| {m['name']} | {o['recall@6']:.3f} | {o['mrr@6']:.3f} | {o['ndcg@6']:.3f} | "
                f"{o['hit@1']:.3f} | {o['not_found_rate']:.3f} | {o['latency_median_ms']:.2f} | {o['latency_p95_ms']:.2f} |"
            )
        print()
        print("By query kind (Recall@6 / MRR@6 / nDCG@6 / Hit@1):")
        for m in methods:
            t = m["by_kind"]["title"]
            p = m["by_kind"]["paraphrase"]
            print(
                f"- {m['name']}: title {t['recall']:.3f}/{t['mrr']:.3f}/{t['ndcg']:.3f}/{t['hit1']:.3f}; "
                f"paraphrase {p['recall']:.3f}/{p['mrr']:.3f}/{p['ndcg']:.3f}/{p['hit1']:.3f}"
            )

        out_path = ROOT / "docs" / "benchmark.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps({"queries": QUERIES, "methods": methods}, indent=2), encoding="utf-8")
        print(f"\nWrote {out_path}")
        await asyncio.to_thread(qdrant.close)


if __name__ == "__main__":
    asyncio.run(main())
