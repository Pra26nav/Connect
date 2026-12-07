from typing import Any

from beanie import PydanticObjectId
from pymongo import ASCENDING, ReturnDocument
from pymongo.errors import DuplicateKeyError
from tenant_core import TenantScopedRepository

from connect_api.db import clients
from connect_api.models import (
    Channel,
    ChannelMember,
    LastMessageSummary,
    Message,
    MessageAttachment,
    Reaction,
)
from connect_api.schemas import MessageOut, ReactionToggleOut
from connect_api.ws.pubsub import PubSubRoomManager

channel_repo = TenantScopedRepository(Channel)
channel_member_repo = TenantScopedRepository(ChannelMember)
message_repo = TenantScopedRepository(Message)
reaction_repo = TenantScopedRepository(Reaction)


def message_to_out(msg: Message) -> MessageOut:
    cleaned_reactions = {k: v for k, v in msg.reactions.items() if v > 0}
    return MessageOut(
        id=str(msg.id),
        workspace_id=msg.workspace_id,
        channel_id=msg.channel_id,
        seq=msg.seq,
        author_id=msg.author_id,
        text=msg.text,
        client_msg_id=msg.client_msg_id,
        thread_root_id=msg.thread_root_id,
        reply_count=msg.reply_count,
        reactions=cleaned_reactions,
        attachments=msg.attachments,
        schema_version=msg.schema_version,
        edited_at=msg.edited_at,
        deleted_at=msg.deleted_at,
        is_deleted=msg.is_deleted,
        created_at=msg.created_at,
    )


async def send_channel_message(
    *,
    workspace_id: str,
    channel_id: str,
    author_id: str,
    text: str,
    room_manager: PubSubRoomManager,
    client_msg_id: str | None = None,
    thread_root_id: str | None = None,
    attachments: list[MessageAttachment] | None = None,
) -> tuple[MessageOut, bool]:
    """Send a message with client_msg_id idempotency, atomic seq, and orjson Pub/Sub publish."""
    if client_msg_id:
        existing = await message_repo.find_one(
            workspace_id,
            {"channel_id": channel_id, "client_msg_id": client_msg_id},
        )
        if existing is not None:
            return message_to_out(existing), True

    if thread_root_id:
        root_msg = await message_repo.find_one(
            workspace_id,
            {"_id": PydanticObjectId(thread_root_id), "channel_id": channel_id},
        )
        if root_msg is None:
            raise LookupError("Thread root message not found")

    channel_collection = Channel.get_pymongo_collection()
    updated_raw = await channel_collection.find_one_and_update(
        {"_id": PydanticObjectId(channel_id), "workspace_id": workspace_id},
        {"$inc": {"last_seq": 1}},
        return_document=ReturnDocument.AFTER,
    )
    if updated_raw is None:
        raise LookupError("Channel not found")

    seq = int(updated_raw["last_seq"])
    message = Message(
        workspace_id=workspace_id,
        channel_id=channel_id,
        seq=seq,
        author_id=author_id,
        text=text,
        client_msg_id=client_msg_id,
        thread_root_id=thread_root_id,
        attachments=attachments or [],
    )
    try:
        inserted = await message_repo.insert(workspace_id, message)
    except DuplicateKeyError:
        if client_msg_id:
            existing = await message_repo.find_one(
                workspace_id,
                {"channel_id": channel_id, "client_msg_id": client_msg_id},
            )
            if existing is not None:
                return message_to_out(existing), True
        raise

    if thread_root_id:
        await message_repo.update_by_id(
            workspace_id,
            thread_root_id,
            {"$inc": {"reply_count": 1}},
        )
    else:
        summary = LastMessageSummary(
            message_id=str(inserted.id),
            seq=seq,
            author_id=author_id,
            text=inserted.text,
            created_at=inserted.created_at,
        )
        await channel_repo.update_by_id(
            workspace_id,
            channel_id,
            {"$set": {"last_message": summary.model_dump(mode="json")}},
        )

    await channel_member_repo.update_one(
        workspace_id,
        {"channel_id": channel_id, "user_id": author_id},
        {"$set": {"last_read_seq": seq}},
    )

    out = message_to_out(inserted)
    event: dict[str, Any] = {
        "type": "message.created",
        "workspace_id": workspace_id,
        "channel_id": channel_id,
        "message": out.model_dump(mode="json"),
    }
    await room_manager.publish(workspace_id, channel_id, event)

    if clients.arq_pool is not None:
        await clients.arq_pool.enqueue_job(
            "index_message_in_search",
            workspace_id,
            str(inserted.id),
        )

    return out, False


async def toggle_message_reaction(
    *,
    workspace_id: str,
    channel_id: str,
    message_id: str,
    user_id: str,
    emoji: str,
    room_manager: PubSubRoomManager,
) -> ReactionToggleOut:
    """Toggle reaction in reactions collection and maintain O(1) counts on Message."""
    clean_emoji = emoji.strip()
    if not clean_emoji or "." in clean_emoji or "$" in clean_emoji or len(clean_emoji) > 16:
        raise ValueError("Invalid emoji reaction")

    msg = await message_repo.find_one(
        workspace_id,
        {"_id": PydanticObjectId(message_id), "channel_id": channel_id},
    )
    if msg is None or msg.is_deleted:
        raise LookupError("Message not found")

    existing = await reaction_repo.find_one(
        workspace_id,
        {"message_id": message_id, "user_id": user_id, "emoji": clean_emoji},
    )

    msg_collection = Message.get_pymongo_collection()
    if existing is None:
        try:
            await reaction_repo.insert(
                workspace_id,
                Reaction(
                    workspace_id=workspace_id,
                    channel_id=channel_id,
                    message_id=message_id,
                    user_id=user_id,
                    emoji=clean_emoji,
                ),
            )
            active = True
            updated_raw = await msg_collection.find_one_and_update(
                {"_id": PydanticObjectId(message_id), "workspace_id": workspace_id},
                {"$inc": {f"reactions.{clean_emoji}": 1}},
                return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError:
            active = True
            updated_raw = await msg_collection.find_one(
                {"_id": PydanticObjectId(message_id), "workspace_id": workspace_id}
            )
    else:
        deleted = await reaction_repo.delete_one(
            workspace_id,
            {"message_id": message_id, "user_id": user_id, "emoji": clean_emoji},
        )
        active = False
        if deleted > 0:
            updated_raw = await msg_collection.find_one_and_update(
                {"_id": PydanticObjectId(message_id), "workspace_id": workspace_id},
                {"$inc": {f"reactions.{clean_emoji}": -1}},
                return_document=ReturnDocument.AFTER,
            )
            if updated_raw and updated_raw.get("reactions", {}).get(clean_emoji, 0) <= 0:
                updated_raw = await msg_collection.find_one_and_update(
                    {"_id": PydanticObjectId(message_id), "workspace_id": workspace_id},
                    {"$unset": {f"reactions.{clean_emoji}": ""}},
                    return_document=ReturnDocument.AFTER,
                )
        else:
            updated_raw = await msg_collection.find_one(
                {"_id": PydanticObjectId(message_id), "workspace_id": workspace_id}
            )

    raw_counts = (updated_raw or {}).get("reactions", {})
    counts = {k: int(v) for k, v in raw_counts.items() if int(v) > 0}

    await room_manager.publish(
        workspace_id,
        channel_id,
        {
            "type": "reaction.updated",
            "workspace_id": workspace_id,
            "channel_id": channel_id,
            "message_id": message_id,
            "emoji": clean_emoji,
            "user_id": user_id,
            "active": active,
            "reactions": counts,
        },
    )

    return ReactionToggleOut(
        message_id=message_id,
        emoji=clean_emoji,
        active=active,
        reactions=counts,
    )


async def get_missed_messages(
    *,
    workspace_id: str,
    channel_id: str,
    last_seq: int,
    limit: int = 500,
) -> list[MessageOut]:
    """Fetch missed messages in ascending seq order for reconnect catch-up/replay."""
    rows = await message_repo.find_many(
        workspace_id,
        {"channel_id": channel_id, "seq": {"$gt": last_seq}},
        sort=[("seq", ASCENDING)],
        limit=limit,
    )
    return [message_to_out(m) for m in rows]
