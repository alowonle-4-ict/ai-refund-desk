"""FastAPI application entrypoint."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import admin, router
from app.config import get_settings
from app.seed import seed_if_empty

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    if settings.seed_on_startup:
        seed_if_empty()
    logging.getLogger("app").info("LLM provider: %s", settings.resolved_provider)
    yield


app = FastAPI(
    title="AI Refund Desk API",
    version="1.0.0",
    description="AI-assisted refund decisions: Claude classifies and explains, a deterministic policy engine decides.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in get_settings().cors_origins.split(",") if o.strip()],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-Admin-Token"],
)
app.include_router(router)
app.include_router(admin)
