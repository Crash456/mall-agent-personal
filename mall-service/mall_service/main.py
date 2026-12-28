from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from mall_service.api.router import api_router
from mall_service.core.config import get_settings
from mall_service.demo_mcp import demo_mcp


def create_app() -> FastAPI:
    mcp_app = demo_mcp.streamable_http_app(
        streamable_http_path="/", stateless_http=True, json_response=True
    )
    session_manager = demo_mcp.session_manager

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with session_manager.run():
            yield

    app = FastAPI(
        title="Mall Mock Service",
        description="Deterministic commerce API used by the mall agent.",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.include_router(api_router, prefix="/api/v1")
    app.add_api_route("/", root, include_in_schema=False)
    app.mount("/mcp", mcp_app)
    return app


def root() -> dict[str, str]:
    return {
        "service": get_settings().app_name,
        "docs": "/docs",
    }


app = create_app()
