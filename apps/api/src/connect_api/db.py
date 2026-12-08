from typing import Any

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from beanie import init_beanie
from pymongo import AsyncMongoClient as AsyncIOMotorClient
from redis.asyncio import Redis

from connect_api.config import Settings, get_settings
from connect_api.models import ALL_DOCUMENTS


class DatabaseClients:
    mongo_client: AsyncIOMotorClient[Any] | Any | None = None
    redis_client: Redis | None = None
    arq_pool: ArqRedis | None = None


clients = DatabaseClients()


async def init_db(settings: Settings | None = None) -> DatabaseClients:
    cfg = settings or get_settings()
    if clients.mongo_client is None:
        clients.mongo_client = AsyncIOMotorClient(cfg.mongodb_uri)
        await init_beanie(
            database=clients.mongo_client[cfg.mongodb_db],
            document_models=ALL_DOCUMENTS,
        )
    if clients.redis_client is None:
        clients.redis_client = Redis.from_url(cfg.redis_url, decode_responses=True)
    if clients.arq_pool is None:
        clients.arq_pool = await create_pool(RedisSettings.from_dsn(cfg.redis_url))
    return clients


async def close_db() -> None:
    if clients.arq_pool is not None:
        await clients.arq_pool.close()
        clients.arq_pool = None
    if clients.redis_client is not None:
        await clients.redis_client.aclose()
        clients.redis_client = None
    if clients.mongo_client is not None:
        aclose = getattr(clients.mongo_client, "aclose", None)
        if callable(aclose):
            await aclose()
        else:
            clients.mongo_client.close()
        clients.mongo_client = None
