from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", populate_by_name=True
    )

    app_name: str = "ClauseSense"
    cors_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173,"
        "http://localhost:4173,http://127.0.0.1:4173"
    )

    cache_dir: Path = Path(".cache/legal_summarizer")
    use_cache: bool = True
    max_upload_mb: int = 25
    max_pages: int = 200
    max_clauses: int = 8

    ocr_fallback: bool = True

    llm_provider: Literal["auto", "openai", "ollama", "extractive"] = "auto"
    llm_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("LLM_API_KEY", "OPENAI_API_KEY"),
    )
    llm_base_url: str = Field(
        default="https://api.openai.com/v1",
        validation_alias=AliasChoices("LLM_BASE_URL", "OPENAI_BASE_URL"),
    )
    llm_model: str = Field(
        default="gpt-4o-mini",
        validation_alias=AliasChoices("LLM_MODEL", "OPENAI_MODEL"),
    )

    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3.5:0.8b"
    ollama_reasoning_effort: str = "none"

    embedding_model: str | None = None
    embedding_base_url: str | None = None
    embedding_api_key: str | None = None
    local_embedding_dim: int = 384

    qdrant_url: str | None = None
    qdrant_api_key: str | None = None
    qdrant_collection: str = "legal_chunks"
    qdrant_timeout_seconds: float = 10.0
    qdrant_min_score: float = 0.25

    llm_timeout_seconds: float = 120.0
    max_concurrency: int = 4
    top_k: int = 6
    chunk_size: int = 1200
    chunk_overlap: int = 150
    llm_max_tokens: int = 500

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
