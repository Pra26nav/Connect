import logging
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import orjson
from beanie import PydanticObjectId
from connect_api.ai import index_channel_message_chunk
from connect_api.config import get_settings
from connect_api.db import clients
from connect_api.models import Channel, Message, Notification, User
from connect_api.scheduling import dispatch_due_scheduled_messages
from connect_api.search import FILTERABLE_ATTRIBUTES, MEILI_MESSAGES_INDEX, SORTABLE_ATTRIBUTES
from connect_api.ws.pubsub import PubSubRoomManager, room_key
from tenant_core import TenantScopedRepository

from connect_worker.unfurl import SSRFBlockedError, fetch_unfurl_metadata

logger = logging.getLogger(__name__)
channel_repo = TenantScopedRepository(Channel)
message_repo = TenantScopedRepository(Message)
notification_repo = TenantScopedRepository(Notification)
_meili_settings_synced = False


async def _ensure_meili_settings(
    http_client: httpx.AsyncClient, meili_url: str, master_key: str
) -> None:
    global _meili_settings_synced
    if _meili_settings_synced:
        return
    headers = {"Authorization": f"Bearer {master_key}"}
    await http_client.patch(
        f"{meili_url}/indexes/{MEILI_MESSAGES_INDEX}/settings",
        headers=headers,
        json={
            "filterableAttributes": FILTERABLE_ATTRIBUTES,
            "sortableAttributes": SORTABLE_ATTRIBUTES,
        },
        timeout=5.0,
    )
    _meili_settings_synced = True


async def index_message_in_search(
    ctx: dict[str, Any], workspace_id: str, message_id: str
) -> dict[str, Any]:
    """Fetch a tenant-scoped Message using shared models and index it into Meilisearch."""
    message = await message_repo.get_by_id(workspace_id, message_id)
    if message is None:
        logger.warning("Message %s not found in workspace %s", message_id, workspace_id)
        return {"indexed": False, "reason": "not_found"}

    settings = get_settings()
    http_client: httpx.AsyncClient | None = ctx.get("http_client")
    if http_client is None:
        return {"indexed": False, "reason": "no_http_client"}

    channel = await channel_repo.get_by_id(workspace_id, message.channel_id)
    author = None
    try:
        author = await User.get(PydanticObjectId(message.author_id))
    except Exception:
        author = None

    await _ensure_meili_settings(
        http_client, settings.meilisearch_url, settings.meilisearch_master_key
    )

    doc = {
        "id": str(message.id),
        "workspace_id": message.workspace_id,
        "channel_id": message.channel_id,
        "channel_slug": channel.slug if channel is not None else None,
        "seq": message.seq,
        "author_id": message.author_id,
        "author_username": author.username if author is not None else None,
        "text": message.text,
        "thread_root_id": message.thread_root_id,
        "is_deleted": message.is_deleted,
        "created_at": message.created_at.isoformat(),
        "created_at_ts": int(message.created_at.timestamp()),
    }

    headers = {"Authorization": f"Bearer {settings.meilisearch_master_key}"}
    resp = await http_client.post(
        f"{settings.meilisearch_url}/indexes/{MEILI_MESSAGES_INDEX}/documents",
        headers=headers,
        json=[doc],
        timeout=10.0,
    )
    resp.raise_for_status()
    return {"indexed": True, "workspace_id": workspace_id, "message_id": message_id}


async def process_file_attachment(
    _ctx: dict[str, Any], workspace_id: str, message_id: str, object_key: str
) -> dict[str, str]:
    """Placeholder async task for virus scanning or thumbnail generation of MinIO uploads."""
    logger.info(
        "Processing attachment %s for message %s in workspace %s",
        object_key,
        message_id,
        workspace_id,
    )
    return {
        "status": "processed",
        "workspace_id": workspace_id,
        "message_id": message_id,
        "object_key": object_key,
    }


async def unfurl_message_links(
    ctx: dict[str, Any],
    workspace_id: str,
    channel_id: str,
    message_id: str,
    urls: list[str],
) -> dict[str, Any]:
    """Fetch SSRF-checked OpenGraph metadata, cache 24h in Redis, and broadcast via WS."""
    http_client: httpx.AsyncClient | None = ctx.get("http_client")
    redis_client = ctx.get("redis_client", clients.redis_client)
    if http_client is None or not urls:
        return {"unfurled": 0}

    unfurls: list[dict[str, Any]] = []
    for raw_url in urls[:5]:
        try:
            meta = await fetch_unfurl_metadata(
                raw_url,
                http_client=http_client,
                redis_client=redis_client,
            )
            if meta is not None:
                unfurls.append(meta)
        except SSRFBlockedError as exc:
            logger.warning("SSRF blocked unfurl for %s: %s", raw_url, exc)
        except Exception as exc:
            logger.info("Unfurl skipped for %s: %s", raw_url, exc)

    if not unfurls:
        return {"unfurled": 0}

    await message_repo.update_by_id(
        workspace_id,
        message_id,
        {"$set": {"unfurls": unfurls}},
    )

    if redis_client is not None:
        event = {
            "type": "message.unfurls_updated",
            "workspace_id": workspace_id,
            "channel_id": channel_id,
            "message_id": message_id,
            "unfurls": unfurls,
        }
        await redis_client.publish(room_key(workspace_id, channel_id), orjson.dumps(event))

    return {"unfurled": len(unfurls), "message_id": message_id}


async def send_missed_mention_digests(ctx: dict[str, Any]) -> dict[str, int]:
    """Cron job sending email digests for unread @mentions not yet digested."""
    min_age_sec = int(ctx.get("digest_min_age_seconds", 600))
    cutoff = datetime.now(UTC) - timedelta(seconds=min_age_sec)

    pending = await Notification.find(
        {
            "kind": "mention",
            "read_at": None,
            "digest_sent_at": None,
            "created_at": {"$lte": cutoff},
        }
    ).to_list()

    if not pending:
        return {"digests_sent": 0, "notifications_marked": 0}

    grouped: dict[tuple[str, str], list[Notification]] = defaultdict(list)
    for notif in pending:
        grouped[(notif.workspace_id, notif.user_id)].append(notif)

    email_sender = ctx.get("email_sender")
    now = datetime.now(UTC)
    digests_sent = 0
    notifications_marked = 0

    for (workspace_id, user_id), items in grouped.items():
        user = await User.get(user_id)
        if user is None:
            continue
        if email_sender is not None:
            await email_sender(
                to_email=user.email,
                workspace_id=workspace_id,
                notifications=items,
            )
        else:
            logger.info(
                "Digest email queued for %s (%d unread mentions in workspace %s)",
                user.email,
                len(items),
                workspace_id,
            )

        for notif in items:
            await notification_repo.update_by_id(
                workspace_id,
                notif.id,
                {"$set": {"digest_sent_at": now}},
            )
            notifications_marked += 1
        digests_sent += 1

    return {"digests_sent": digests_sent, "notifications_marked": notifications_marked}


async def index_message_chunk(
    ctx: dict[str, Any],
    workspace_id: str,
    channel_id: str,
    message_id: str,
) -> dict[str, Any]:
    """Chunk new channel messages and store embeddings in MongoDB + per-tenant FAISS index."""
    return await index_channel_message_chunk(
        workspace_id=workspace_id,
        channel_id=channel_id,
        message_id=message_id,
        http_client=ctx.get("http_client"),
    )


async def process_scheduled_messages(ctx: dict[str, Any]) -> dict[str, int]:
    """ARQ cron job polling scheduled_msgs {status: pending, run_at <= now}."""
    room_manager = ctx.get("room_manager") or PubSubRoomManager(
        redis_getter=lambda: clients.redis_client
    )
    return await dispatch_due_scheduled_messages(room_manager=room_manager)
