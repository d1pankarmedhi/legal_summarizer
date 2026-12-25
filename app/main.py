from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.config import Settings, get_settings
from app.services.cache import Cache
from app.services.documents import DocumentStore
from app.services.jobs import JobManager
from app.services.qdrant_store import QdrantStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        await asyncio.to_thread(app.state.qdrant.close)

    app = FastAPI(
        title=settings.app_name,
        version="0.2.0",
        description="Upload a legal PDF, pick clauses, and get streamed plain-English summaries.",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.cache = Cache(settings)
    app.state.qdrant = QdrantStore(settings)
    app.state.store = DocumentStore(settings, app.state.cache, app.state.qdrant)
    app.state.jobs = JobManager()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(router)

    frontend_dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if frontend_dist.exists():
        app.mount("/", StaticFiles(directory=frontend_dist, html=True), name="frontend")

    return app


app = create_app()
