from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from tenant_core import TenantScopedRepository

from connect_api.models import CanvasBlock, CanvasChecklistItem, ChannelCanvas
from connect_api.schemas import (
    CanvasBlockIn,
    CanvasBlockOut,
    CanvasChecklistItemOut,
    CanvasOut,
)

if TYPE_CHECKING:
    from connect_api.ws.pubsub import PubSubRoomManager

canvas_repo = TenantScopedRepository(ChannelCanvas)
_canvas_locks: dict[tuple[str, str], asyncio.Lock] = {}


def _get_lock(workspace_id: str, channel_id: str) -> asyncio.Lock:
    key = (workspace_id, channel_id)
    lock = _canvas_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _canvas_locks[key] = lock
    return lock


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


def _is_lock_active(
    lock_owner: str | None,
    lock_expires_at: datetime | None,
    now: datetime,
) -> bool:
    if not lock_owner or lock_expires_at is None:
        return False
    exp = _ensure_utc(lock_expires_at)
    return exp is not None and exp > now


class CanvasConflictError(Exception):
    def __init__(self, code: str, message: str, canvas: CanvasOut) -> None:
        self.code = code
        self.message = message
        self.canvas = canvas
        super().__init__(message)


def _prune_expired_locks(canvas: ChannelCanvas, now: datetime) -> tuple[ChannelCanvas, bool]:
    changed = False
    for block in canvas.blocks:
        if block.lock_owner and not _is_lock_active(block.lock_owner, block.lock_expires_at, now):
            block.lock_owner = None
            block.lock_expires_at = None
            changed = True

    if canvas.lock_owner and not _is_lock_active(canvas.lock_owner, canvas.lock_expires_at, now):
        canvas.lock_owner = None
        canvas.lock_expires_at = None
        changed = True

    return canvas, changed


def _compute_doc_lock_summary(
    canvas: ChannelCanvas,
    now: datetime,
    *,
    explicit_doc_owner: str | None = None,
    explicit_doc_expires: datetime | None = None,
) -> tuple[str | None, datetime | None]:
    if _is_lock_active(explicit_doc_owner, explicit_doc_expires, now):
        return explicit_doc_owner, _ensure_utc(explicit_doc_expires)

    for block in canvas.blocks:
        if _is_lock_active(block.lock_owner, block.lock_expires_at, now):
            return block.lock_owner, _ensure_utc(block.lock_expires_at)
    return None, None


def canvas_to_out(canvas: ChannelCanvas, now: datetime | None = None) -> CanvasOut:
    ref_now = now or datetime.now(UTC)
    blocks_out: list[CanvasBlockOut] = []
    for block in canvas.blocks:
        active_lock = _is_lock_active(block.lock_owner, block.lock_expires_at, ref_now)
        blocks_out.append(
            CanvasBlockOut(
                id=block.id,
                type=block.type,
                content=block.content,
                items=[
                    CanvasChecklistItemOut(id=it.id, text=it.text, checked=it.checked)
                    for it in block.items
                ],
                lock_owner=block.lock_owner if active_lock else None,
                lock_expires_at=(
                    _ensure_utc(block.lock_expires_at) if active_lock else None
                ),
                updated_by=block.updated_by,
                updated_at=_ensure_utc(block.updated_at) or ref_now,
            )
        )

    doc_lock_active = _is_lock_active(canvas.lock_owner, canvas.lock_expires_at, ref_now)
    return CanvasOut(
        id=str(canvas.id),
        workspace_id=canvas.workspace_id,
        channel_id=canvas.channel_id,
        blocks=blocks_out,
        lock_owner=canvas.lock_owner if doc_lock_active else None,
        lock_expires_at=_ensure_utc(canvas.lock_expires_at) if doc_lock_active else None,
        version=canvas.version,
        updated_at=_ensure_utc(canvas.updated_at) or ref_now,
    )


def _starter_blocks(channel_name: str, now: datetime) -> list[CanvasBlock]:
    return [
        CanvasBlock(
            id="blk-overview",
            type="markdown",
            content=(
                f"**#{channel_name} Notes**\n"
                "Capture channel decisions, links, and context here."
            ),
            items=[],
            updated_at=now,
        ),
        CanvasBlock(
            id="blk-checklist",
            type="checklist",
            content="Action Items",
            items=[
                CanvasChecklistItem(
                    id="chk-1",
                    text="Pin key links and milestones",
                    checked=False,
                )
            ],
            updated_at=now,
        ),
    ]


async def _load_or_create_doc(
    workspace_id: str, channel_id: str, channel_name: str
) -> ChannelCanvas:
    doc = await canvas_repo.find_one(workspace_id, {"channel_id": channel_id})
    if doc is not None:
        return doc

    now = datetime.now(UTC)
    starter = ChannelCanvas(
        workspace_id=workspace_id,
        channel_id=channel_id,
        blocks=_starter_blocks(channel_name, now),
        version=1,
        updated_at=now,
    )
    try:
        return await canvas_repo.insert(workspace_id, starter)
    except DuplicateKeyError:
        existing = await canvas_repo.find_one(workspace_id, {"channel_id": channel_id})
        if existing is None:
            raise
        return existing


def _blocks_signature(block: CanvasBlock | CanvasBlockIn) -> dict[str, Any]:
    return {
        "type": block.type,
        "content": block.content,
        "items": [{"id": it.id, "text": it.text, "checked": it.checked} for it in block.items],
    }


async def get_channel_canvas(
    *, workspace_id: str, channel_id: str, channel_name: str
) -> CanvasOut:
    doc = await _load_or_create_doc(workspace_id, channel_id, channel_name)
    now = datetime.now(UTC)
    return canvas_to_out(doc, now)


async def update_channel_canvas(
    *,
    workspace_id: str,
    channel_id: str,
    channel_name: str,
    user_id: str,
    expected_version: int,
    blocks: list[CanvasBlockIn],
    room_manager: PubSubRoomManager,
) -> CanvasOut:
    async with _get_lock(workspace_id, channel_id):
        doc = await _load_or_create_doc(workspace_id, channel_id, channel_name)
        now = datetime.now(UTC)
        _prune_expired_locks(doc, now)

        if doc.version != expected_version:
            raise CanvasConflictError(
                "VERSION_CONFLICT",
                f"Canvas version mismatch: expected v{expected_version}, latest is v{doc.version}",
                canvas_to_out(doc, now),
            )

        existing_by_id = {b.id: b for b in doc.blocks}
        incoming_ids = {b.id for b in blocks}

        # Enforce whole-doc lock only when no block holds it (or when another user holds doc lock
        # that isn't simply mirroring a separate unlocked block)
        any_block_locked_by_doc_owner = any(
            b.lock_owner == doc.lock_owner and _is_lock_active(b.lock_owner, b.lock_expires_at, now)
            for b in doc.blocks
        )
        if (
            doc.lock_owner
            and doc.lock_owner != user_id
            and _is_lock_active(doc.lock_owner, doc.lock_expires_at, now)
            and not any_block_locked_by_doc_owner
        ):
            raise CanvasConflictError(
                "LOCK_CONFLICT",
                "Canvas is currently locked by another collaborator",
                canvas_to_out(doc, now),
            )

        # Verify no deleted or modified block is actively locked by another user
        for old_id, old_block in existing_by_id.items():
            if not _is_lock_active(old_block.lock_owner, old_block.lock_expires_at, now):
                continue
            if old_block.lock_owner == user_id:
                continue
            if old_id not in incoming_ids:
                raise CanvasConflictError(
                    "LOCK_CONFLICT",
                    f"Block '{old_id}' is locked for editing by another collaborator",
                    canvas_to_out(doc, now),
                )

        next_blocks: list[CanvasBlock] = []
        for incoming in blocks:
            prev = existing_by_id.get(incoming.id)
            if (
                prev is not None
                and _is_lock_active(prev.lock_owner, prev.lock_expires_at, now)
                and prev.lock_owner != user_id
                and _blocks_signature(prev) != _blocks_signature(incoming)
            ):
                raise CanvasConflictError(
                    "LOCK_CONFLICT",
                    f"Block '{incoming.id}' is locked for editing by another collaborator",
                    canvas_to_out(doc, now),
                )

            changed = prev is None or _blocks_signature(prev) != _blocks_signature(incoming)
            preserve_lock = (
                prev is not None
                and _is_lock_active(prev.lock_owner, prev.lock_expires_at, now)
            )
            next_blocks.append(
                CanvasBlock(
                    id=incoming.id,
                    type=incoming.type,
                    content=incoming.content,
                    items=[
                        CanvasChecklistItem(id=it.id, text=it.text, checked=it.checked)
                        for it in incoming.items
                    ],
                    lock_owner=prev.lock_owner if (preserve_lock and prev) else None,
                    lock_expires_at=(
                        _ensure_utc(prev.lock_expires_at) if (preserve_lock and prev) else None
                    ),
                    updated_by=user_id if changed else (prev.updated_by if prev else user_id),
                    updated_at=now if changed else (_ensure_utc(prev.updated_at) if prev else now),
                )
            )

        doc.blocks = next_blocks
        explicit_owner = (
            doc.lock_owner
            if (
                not any_block_locked_by_doc_owner
                and _is_lock_active(doc.lock_owner, doc.lock_expires_at, now)
            )
            else None
        )
        explicit_exp = doc.lock_expires_at if explicit_owner else None
        summary_owner, summary_exp = _compute_doc_lock_summary(
            doc, now, explicit_doc_owner=explicit_owner, explicit_doc_expires=explicit_exp
        )

        collection = ChannelCanvas.get_pymongo_collection()
        updated_raw = await collection.find_one_and_update(
            {
                "workspace_id": workspace_id,
                "channel_id": channel_id,
                "version": expected_version,
            },
            {
                "$set": {
                    "blocks": [b.model_dump(mode="python") for b in next_blocks],
                    "lock_owner": summary_owner,
                    "lock_expires_at": summary_exp,
                    "updated_at": now,
                },
                "$inc": {"version": 1},
            },
            return_document=ReturnDocument.AFTER,
        )
        if updated_raw is None:
            latest = await _load_or_create_doc(workspace_id, channel_id, channel_name)
            raise CanvasConflictError(
                "VERSION_CONFLICT",
                f"Canvas version mismatch: expected v{expected_version}, "
                f"latest is v{latest.version}",
                canvas_to_out(latest, now),
            )

        updated_doc = ChannelCanvas.model_validate(updated_raw)
        out = canvas_to_out(updated_doc, now)

    await room_manager.publish(
        workspace_id,
        channel_id,
        {
            "type": "canvas.updated",
            "workspace_id": workspace_id,
            "channel_id": channel_id,
            "canvas": out.model_dump(mode="json"),
            "updated_by": user_id,
        },
    )
    return out


async def acquire_canvas_lock(
    *,
    workspace_id: str,
    channel_id: str,
    channel_name: str,
    user_id: str,
    block_id: str | None = None,
    ttl_seconds: int = 30,
    room_manager: PubSubRoomManager,
) -> CanvasOut:
    async with _get_lock(workspace_id, channel_id):
        doc = await _load_or_create_doc(workspace_id, channel_id, channel_name)
        now = datetime.now(UTC)
        _prune_expired_locks(doc, now)
        expires_at = now + timedelta(seconds=ttl_seconds)

        if block_id is not None:
            target = next((b for b in doc.blocks if b.id == block_id), None)
            if target is None:
                raise LookupError(f"Canvas block '{block_id}' not found")
            if (
                _is_lock_active(target.lock_owner, target.lock_expires_at, now)
                and target.lock_owner != user_id
            ):
                raise CanvasConflictError(
                    "LOCK_CONFLICT",
                    f"Block '{block_id}' is already locked by another collaborator",
                    canvas_to_out(doc, now),
                )
            target.lock_owner = user_id
            target.lock_expires_at = expires_at
            doc.lock_owner = user_id
            doc.lock_expires_at = expires_at
        else:
            for block in doc.blocks:
                if (
                    _is_lock_active(block.lock_owner, block.lock_expires_at, now)
                    and block.lock_owner != user_id
                ):
                    raise CanvasConflictError(
                        "LOCK_CONFLICT",
                        f"Block '{block.id}' is currently locked by another collaborator",
                        canvas_to_out(doc, now),
                    )
            if (
                _is_lock_active(doc.lock_owner, doc.lock_expires_at, now)
                and doc.lock_owner != user_id
            ):
                raise CanvasConflictError(
                    "LOCK_CONFLICT",
                    "Canvas is already locked by another collaborator",
                    canvas_to_out(doc, now),
                )
            doc.lock_owner = user_id
            doc.lock_expires_at = expires_at

        collection = ChannelCanvas.get_pymongo_collection()
        updated_raw = await collection.find_one_and_update(
            {"workspace_id": workspace_id, "channel_id": channel_id},
            {
                "$set": {
                    "blocks": [b.model_dump(mode="python") for b in doc.blocks],
                    "lock_owner": doc.lock_owner,
                    "lock_expires_at": doc.lock_expires_at,
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        updated_doc = ChannelCanvas.model_validate(updated_raw) if updated_raw else doc
        out = canvas_to_out(updated_doc, now)

    await room_manager.publish(
        workspace_id,
        channel_id,
        {
            "type": "canvas.lock.acquired",
            "workspace_id": workspace_id,
            "channel_id": channel_id,
            "block_id": block_id,
            "lock_owner": user_id,
            "lock_expires_at": expires_at.isoformat(),
            "version": out.version,
        },
    )
    return out


async def release_canvas_lock(
    *,
    workspace_id: str,
    channel_id: str,
    channel_name: str,
    user_id: str,
    block_id: str | None = None,
    force: bool = False,
    room_manager: PubSubRoomManager,
) -> CanvasOut:
    async with _get_lock(workspace_id, channel_id):
        doc = await _load_or_create_doc(workspace_id, channel_id, channel_name)
        now = datetime.now(UTC)
        _prune_expired_locks(doc, now)

        if block_id is not None:
            target = next((b for b in doc.blocks if b.id == block_id), None)
            if target is not None:
                if (
                    _is_lock_active(target.lock_owner, target.lock_expires_at, now)
                    and target.lock_owner != user_id
                    and not force
                ):
                    raise CanvasConflictError(
                        "LOCK_CONFLICT",
                        f"Only the lock holder can release block '{block_id}'",
                        canvas_to_out(doc, now),
                    )
                if target.lock_owner == user_id or force:
                    target.lock_owner = None
                    target.lock_expires_at = None
        else:
            for block in doc.blocks:
                if block.lock_owner == user_id or force:
                    block.lock_owner = None
                    block.lock_expires_at = None
            if doc.lock_owner == user_id or force:
                doc.lock_owner = None
                doc.lock_expires_at = None

        doc.lock_owner, doc.lock_expires_at = _compute_doc_lock_summary(doc, now)

        collection = ChannelCanvas.get_pymongo_collection()
        updated_raw = await collection.find_one_and_update(
            {"workspace_id": workspace_id, "channel_id": channel_id},
            {
                "$set": {
                    "blocks": [b.model_dump(mode="python") for b in doc.blocks],
                    "lock_owner": doc.lock_owner,
                    "lock_expires_at": doc.lock_expires_at,
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        updated_doc = ChannelCanvas.model_validate(updated_raw) if updated_raw else doc
        out = canvas_to_out(updated_doc, now)

    await room_manager.publish(
        workspace_id,
        channel_id,
        {
            "type": "canvas.lock.released",
            "workspace_id": workspace_id,
            "channel_id": channel_id,
            "block_id": block_id,
            "released_by": user_id,
            "version": out.version,
        },
    )
    return out


async def release_user_locks_on_disconnect(
    workspace_id: str,
    user_id: str,
    room_manager: PubSubRoomManager,
) -> None:
    canvases = await canvas_repo.find_many(
        workspace_id,
        {"$or": [{"lock_owner": user_id}, {"blocks.lock_owner": user_id}]},
        limit=50,
    )
    for canvas in canvases:
        released_blocks = [b.id for b in canvas.blocks if b.lock_owner == user_id]
        await release_canvas_lock(
            workspace_id=workspace_id,
            channel_id=canvas.channel_id,
            channel_name="channel",
            user_id=user_id,
            block_id=released_blocks[0] if len(released_blocks) == 1 else None,
            room_manager=room_manager,
        )
