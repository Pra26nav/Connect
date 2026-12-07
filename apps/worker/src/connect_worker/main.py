from typing import Any, ClassVar

import httpx
from arq import cron
from arq.connections import RedisSettings
from connect_api.config import get_settings
from connect_api.db import close_db, init_db

from connect_worker.tasks import (
    index_message_chunk,
    index_message_in_search,
    process_file_attachment,
    process_scheduled_messages,
    send_missed_mention_digests,
    unfurl_message_links,
)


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
    functions: ClassVar[list[Any]] = [
        index_message_in_search,
        index_message_chunk,
        process_file_attachment,
        process_scheduled_messages,
        unfurl_message_links,
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(send_missed_mention_digests, minute={0, 15, 30, 45}),
        cron(process_scheduled_messages, second={0, 15, 30, 45}),
    ]
