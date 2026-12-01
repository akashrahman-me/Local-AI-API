import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.v1.router import api_router
from app.clients.base import LLMClient
from app.clients.factory import build_llm_client
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers


def create_app(llm_client: LLMClient | None = None) -> FastAPI:
    """Build the app. Pass llm_client to swap the provider (tests use a fake)."""
    settings = get_settings()
    logging.basicConfig(level=logging.DEBUG if settings.debug else logging.INFO)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Clients start lazily on first use, so startup stays fast.
        app.state.llm_client = llm_client or build_llm_client(settings)
        try:
            yield
        finally:
            await app.state.llm_client.close()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
        lifespan=lifespan,
    )
    register_exception_handlers(app)
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()
