from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from app.config import Settings
from app.models import ExtractedDocument

logger = logging.getLogger(__name__)


def _atomic_write(path: Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(payload, encoding="utf-8")
    temp.replace(path)


class Cache:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.enabled = settings.use_cache
        self.root = settings.cache_dir

    def _document_path(self, sha256: str) -> Path:
        return self.root / "documents" / f"{sha256}-{self.settings.chunk_size}-{self.settings.chunk_overlap}.json"

    def load_document(self, sha256: str) -> ExtractedDocument | None:
        if not self.enabled:
            return None
        path = self._document_path(sha256)
        if not path.exists():
            return None
        try:
            return ExtractedDocument.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Ignoring corrupt document cache %s: %s", path, exc)
            return None

    def save_document(self, document: ExtractedDocument) -> None:
        if not self.enabled:
            return
        try:
            _atomic_write(self._document_path(document.sha256), document.model_dump_json())
        except Exception as exc:
            logger.warning("Could not write document cache: %s", exc)

    @staticmethod
    def summary_key(
        sha256: str, clause: str, provider_name: str, model: str, settings: Settings
    ) -> str:
        raw = "|".join(
            [
                sha256,
                clause.strip().lower(),
                provider_name,
                model,
                str(settings.top_k),
                str(settings.llm_max_tokens),
                str(settings.chunk_size),
                str(settings.chunk_overlap),
                settings.embedding_model or "local-hash",
                f"{settings.qdrant_min_score:.4f}",
                "retrieval-core",
            ]
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _summary_path(self, key: str) -> Path:
        return self.root / "summaries" / f"{key}.json"

    def load_summary(self, key: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        path = self._summary_path(key)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def save_summary(self, key: str, payload: dict[str, Any]) -> None:
        if not self.enabled:
            return
        try:
            _atomic_write(self._summary_path(key), json.dumps(payload, ensure_ascii=False))
        except Exception as exc:
            logger.warning("Could not write summary cache: %s", exc)
