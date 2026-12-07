from typing import Any

import httpx
from arq.connections import RedisSettings
from connect_api.config import get_settings
from connect_api.db import close_db, init_db

from connect_worker.tasks import index_message_in_search, process_file_attachment


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    await init_db(settings)
    ctx["http_client"] = httpx.AsyncClient()


async def shutdown(ctx: dict[str, Any]) -> None:
    http_client: httpx.AsyncClient | None = ctx.get("http_client")
    if http_client is not None:
        await http_client.aclose()
    await close_db()


class WorkerSettings:
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    on_startup = startup
    on_shutdown = shutdown
    functions = [index_message_in_search, process_file_attachment]
