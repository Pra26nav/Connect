import logging
from datetime import UTC, datetime
from typing import Any

from pymongo import ReturnDocument
from tenant_core import TenantScopedRepository

from connect_api.models import Channel, Notification, ScheduledMessage
from connect_api.ws.messages import send_channel_message
from connect_api.ws.pubsub import PubSubRoomManager

logger = logging.getLogger(__name__)
channel_repo = TenantScopedRepository(Channel)
notification_repo = TenantScopedRepository(Notification)
scheduled_repo = TenantScopedRepository(ScheduledMessage)


async def dispatch_due_scheduled_messages(
    *,
    room_manager: PubSubRoomManager,
    now: datetime | None = None,
    batch_size: int = 50,
) -> dict[str, int]:
    """Claim due rows from scheduled_msgs and publish them idempotently."""
    current_time = now or datetime.now(UTC)
    col = ScheduledMessage.get_pymongo_collection()

    processed = 0
    sent = 0
    failed = 0

    for _ in range(batch_size):
        claimed_raw = await col.find_one_and_update(
            {
                "status": "pending",
                "run_at": {"$lte": current_time},
            },
            {
                "$set": {
                    "status": "processing",
                    "updated_at": current_time,
                }
            },
            sort=[("run_at", 1)],
            return_document=ReturnDocument.AFTER,
        )
        if claimed_raw is None:
            break

        processed += 1
        sched_id = str(claimed_raw["_id"])
        workspace_id = str(claimed_raw["workspace_id"])
        channel_id = str(claimed_raw["channel_id"])
        user_id = str(claimed_raw["user_id"])
        kind = claimed_raw.get("kind", "scheduled")
        text = str(claimed_raw["text"])
        thread_root_id = claimed_raw.get("thread_root_id")
        client_msg_id = claimed_raw.get("client_msg_id") or f"sched:{sched_id}"

        try:
            channel = await channel_repo.get_by_id(workspace_id, channel_id)
            if channel is None:
                raise LookupError("Target channel no longer exists")

            msg_out, _ = await send_channel_message(
                workspace_id=workspace_id,
                channel_id=channel_id,
                author_id=user_id,
                text=text,
                room_manager=room_manager,
                client_msg_id=client_msg_id,
                thread_root_id=thread_root_id,
                bot_name="Reminder Bot" if kind == "reminder" else None,
                message_kind="reminder" if kind == "reminder" else "default",
            )

            if kind == "reminder":
                await notification_repo.insert(
                    workspace_id,
                    Notification(
                        workspace_id=workspace_id,
                        user_id=user_id,
                        channel_id=channel_id,
                        message_id=msg_out.id,
                        author_id=user_id,
                        kind="mention",
                        text_preview=text[:180],
                    ),
                )

            await scheduled_repo.update_by_id(
                workspace_id,
                sched_id,
                {
                    "$set": {
                        "status": "sent",
                        "sent_message_id": msg_out.id,
                        "updated_at": datetime.now(UTC),
                    }
                },
            )
            sent += 1
        except Exception as exc:
            logger.warning("Failed to dispatch scheduled message %s: %s", sched_id, exc)
            await scheduled_repo.update_by_id(
                workspace_id,
                sched_id,
                {
                    "$set": {
                        "status": "failed",
                        "error": str(exc)[:400],
                        "updated_at": datetime.now(UTC),
                    }
                },
            )
            failed += 1

    return {"processed": processed, "sent": sent, "failed": failed}


async def run_scheduled_dispatch_job(
    _ctx: dict[str, Any],
    room_manager: PubSubRoomManager,
) -> dict[str, int]:
    return await dispatch_due_scheduled_messages(room_manager=room_manager)
