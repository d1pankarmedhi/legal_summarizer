# Rebuild Plan — Legal Summarizer (ClauseSense)

## Findings (recon)
- `WeaviateStore.__init__` overwrites `api_key` with the URL and never defines `self.url` → every run crashes.
- Pipeline always runs OCR (`extract_from_scanned_pdf`) even though the sample contract has a clean text layer; OCR also needs missing `tesseract` and renders at 72 dpi.
- Heading detection (`line.isupper()`) mislabels 35% of the sample contract under one bogus heading and drops the preamble.
- Weaviate schema is created per request without a vectorizer; exceptions are swallowed; class leaks on error.
- `requirements.txt` is a 222-line pip freeze of an unrelated CUDA/ML environment; `detectron2+cu113` cannot install. LangChain 0.0.306 / SDK 0.28 / Weaviate v3 are all obsolete.
- No tests, no config, no `.env`, no LICENSE, typo `utils/__inti__.py`.

## Target architecture
```
Vite + React + TS  ──/api──▶  FastAPI (uvicorn, async)
  upload + clauses               PDF extract (PyMuPDF text-first, optional OCR)
  SSE progress + tokens          section-aware segmentation + chunking
  streaming summary cards        in-process BM25 (+ optional embeddings, RRF)
  outline + report export        concurrent LLM streaming via OpenAI-compatible / Ollama
                                 disk cache by document SHA + summary cache
```
- No Streamlit, no LangChain, no Weaviate; Qdrant for vectors (remote server via Docker or embedded local fallback), optional OpenAI-compatible embeddings with local hash vectors, OpenAI-compatible or local Ollama LLM, deterministic extractive fallback so the app runs offline.
- Docker Compose runs qdrant + api + web (nginx-served Vite build) for one-command local setup.
- Jobs are async in-process with an event log so SSE reconnects (Last-Event-ID) and polling both work.

## Pipeline improvements
1. **Extraction**: PyMuPDF text layer per page (~10× faster than OCR, lossless), OCR only for near-empty pages, page numbers preserved, timed.
2. **Segmentation**: sequential numbered-heading parser with ALL-CAPS heading check; preamble kept; fallback heuristics for unnumbered docs. Golden fixture: 10 pages, 24 sections.
3. **Chunking**: sentence-aware packing inside sections (~1200 chars / 150 overlap), section heading prepended to index text, page metadata kept for citations.
4. **Retrieval**: BM25 (+ legal synonym expansion) fused with Qdrant vector search via RRF; optional OpenAI-compatible embeddings or local hashed vectors; relevance floor; citations derived deterministically from retrieved sections.
5. **Generation**: contract-analyst prompt, temperature 0, chunk metadata in delimiters, per-clause concurrency, streaming tokens, retries/timeouts, `Clause Not Found` handling without brittle regex mangling.
6. **Caching/perf**: document cache keyed by SHA-256 (skip re-extraction/re-indexing), summary cache, lazy indexing, CPU work in threads, light UI.

## API
- `POST /api/documents` multipart `file` + optional `clauses` JSON → `{document_id, job_id}`
- `POST /api/documents/{id}/summarize` `{clauses:[...]}` → `{job_id}` (reuses cached index)
- `GET /api/jobs/{id}` snapshot; `GET /api/jobs/{id}/stream` SSE events
- `GET /api/documents/{id}` metadata/sections; `GET /api/health`

## Deliverables
- `app/` FastAPI backend + `pyproject.toml` (uv), curated deps
- `frontend/` Vite + React + TS app
- `tests/` for extraction/segmentation/retrieval/API
- `Dockerfile`, `docker-compose.yml`, `frontend/Dockerfile`, `frontend/nginx.conf` (unbuffered SSE proxy)
- Rewritten README, `.env.example`, LICENSE; remove Streamlit/LangChain/Weaviate code
