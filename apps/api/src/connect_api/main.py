from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from tenant_core import TenantIsolationError, TenantResolutionMiddleware, WorkspaceSlugResolver

from connect_api.config import get_settings
from connect_api.db import clients, close_db, init_db
from connect_api.models import Workspace
from connect_api.routes import router
from connect_api.ws import room_manager, ws_router


async def lookup_workspace_id_by_slug(slug: str) -> str | None:
    ws = await Workspace.find_one(Workspace.slug == slug)
    return str(ws.id) if ws is not None else None


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    await init_db(settings)
    try:
        yield
    finally:
        await room_manager.shutdown()
        await close_db()


def create_app(*, slug_resolver: WorkspaceSlugResolver | None = None) -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Connect API",
        version="0.1.0",
        lifespan=lifespan,
    )

    resolver = slug_resolver or WorkspaceSlugResolver(
        lookup_fn=lookup_workspace_id_by_slug,
        redis_getter=lambda: clients.redis_client,
        ttl_seconds=settings.tenant_slug_cache_ttl_seconds,
    )

    app.add_middleware(
        TenantResolutionMiddleware,
        resolver=resolver,
        base_domains=settings.tenant_base_domain_tuple,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(TenantIsolationError)
    async def tenant_isolation_handler(
        _: Request, exc: TenantIsolationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"detail": str(exc), "code": "TENANT_ISOLATION_ERROR"},
        )

    app.include_router(router)
    app.include_router(ws_router)
    return app


app = create_app()
