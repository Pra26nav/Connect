import logging
from typing import Any

import httpx
from connect_api.config import get_settings
from connect_api.models import Message
from tenant_core import TenantScopedRepository

logger = logging.getLogger(__name__)
message_repo = TenantScopedRepository(Message)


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
    doc = {
        "id": str(message.id),
        "workspace_id": message.workspace_id,
        "channel_id": message.channel_id,
        "seq": message.seq,
        "author_id": message.author_id,
        "text": message.text,
        "created_at": message.created_at.isoformat(),
    }

    if http_client is None:
        return {"indexed": False, "reason": "no_http_client"}

    headers = {"Authorization": f"Bearer {settings.meilisearch_master_key}"}
    index_uid = f"messages_{workspace_id}"
    resp = await http_client.post(
        f"{settings.meilisearch_url}/indexes/{index_uid}/documents",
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
