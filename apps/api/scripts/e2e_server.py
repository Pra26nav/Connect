"""Deterministic backend entrypoint for Playwright E2E tests.

Uses live MongoDB + Redis when E2E_USE_LIVE_DB=1 is set; otherwise runs with
in-memory AsyncMongoMockClient + FakeRedis and seeds demo fixtures automatically.
"""

import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import fakeredis.aioredis
import uvicorn
from mongomock_motor import AsyncMongoMockClient

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from connect_api import db as db_module  # noqa: E402
from connect_api.config import get_settings  # noqa: E402
from connect_api.db import close_db, init_db  # noqa: E402
from connect_api.main import create_app  # noqa: E402
from connect_api.ws import room_manager  # noqa: E402
from seed import seed_fixtures  # noqa: E402


class _CompatMockClient(AsyncMongoMockClient):
    def __getitem__(self, name: str) -> Any:
        database = super().__getitem__(name)
        orig_list = database.list_collection_names
        orig_create = database.create_collection
        orig_get_collection = database.get_collection

        async def _compat_list(*args: object, **kwargs: object) -> list[str]:
            kwargs.pop("authorizedCollections", None)
            kwargs.pop("nameOnly", None)
            return await orig_list(*args, **kwargs)

        async def _compat_create(name: str, *args: object, **kwargs: object) -> object:
            kwargs.pop("timeseries", None)
            kwargs.pop("expireAfterSeconds", None)
            await orig_create(name, *args, **kwargs)
            return _compat_get_collection(name)

        def _compat_get_collection(col_name: str, *args: object, **kwargs: object) -> object:
            col = orig_get_collection(col_name, *args, **kwargs)
            orig_create_indexes = col.create_indexes

            async def _compat_create_indexes(
                indexes: list[object], *cargs: object, **ckwargs: object
            ) -> object:
                filtered = [
                    idx
                    for idx in indexes
                    if not getattr(idx, "document", {}).get("partialFilterExpression")
                ]
                if not filtered:
                    return []
                return await orig_create_indexes(filtered, *cargs, **ckwargs)

            col.create_indexes = _compat_create_indexes  # type: ignore[method-assign]
            return col

        database.list_collection_names = _compat_list  # type: ignore[method-assign]
        database.create_collection = _compat_create  # type: ignore[method-assign]
        database.get_collection = _compat_get_collection  # type: ignore[method-assign]
        return database


def build_e2e_app():
    use_live_db = os.environ.get("E2E_USE_LIVE_DB", "0") == "1"

    if not use_live_db:
        fake_server = fakeredis.FakeServer()

        def _mock_redis(*_args: object, **_kwargs: object) -> fakeredis.aioredis.FakeRedis:
            return fakeredis.aioredis.FakeRedis(server=fake_server, decode_responses=True)

        async def _noop_pool(*_args: object, **_kwargs: object) -> None:
            return None

        db_module.AsyncIOMotorClient = lambda *_a, **_kw: _CompatMockClient()  # type: ignore[assignment]
        db_module.Redis.from_url = _mock_redis  # type: ignore[method-assign]
        db_module.create_pool = _noop_pool  # type: ignore[assignment]

    app = create_app()

    @asynccontextmanager
    async def _seeded_lifespan(_app: Any):
        settings = get_settings()
        await init_db(settings)
        await seed_fixtures()
        try:
            yield
        finally:
            await room_manager.shutdown()
            await close_db()

    app.router.lifespan_context = _seeded_lifespan
    return app


app = build_e2e_app()


if __name__ == "__main__":
    port = int(os.environ.get("E2E_API_PORT", os.environ.get("VITE_API_PORT", "8001")))
    os.environ.setdefault(
        "CORS_ORIGINS",
        "http://127.0.0.1:5174,http://localhost:5174,http://127.0.0.1:5173,http://localhost:5173",
    )
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
