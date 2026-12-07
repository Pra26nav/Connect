import asyncio
import json
import re
from contextlib import suppress
from datetime import UTC, datetime
from uuid import uuid4

from beanie import PydanticObjectId
from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from tenant_core import TenantScopedRepository

from connect_api.db import clients
from connect_api.models import Channel, Message, User, Workspace, WorkspaceMember
from connect_api.schemas import (
    ChannelOut,
    CreateChannelIn,
    CreateMessageIn,
    HealthOut,
    MessageOut,
    PaginatedOut,
    UserOut,
    WorkspaceMemberOut,
    WorkspaceOut,
)

router = APIRouter()

member_repo = TenantScopedRepository(WorkspaceMember)
channel_repo = TenantScopedRepository(Channel)
message_repo = TenantScopedRepository(Message)


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "channel"


def _ws_to_out(ws: Workspace) -> WorkspaceOut:
    return WorkspaceOut(
        id=str(ws.id),
        slug=ws.slug,
        name=ws.name,
        plan=ws.plan,
        created_at=ws.created_at,
        updated_at=ws.updated_at,
    )


def _user_to_out(user: User) -> UserOut:
    return UserOut(
        id=str(user.id),
        email=user.email,
        username=user.username,
        display_name=user.display_name,
        avatar_url=user.avatar_url,
        is_active=user.is_active,
        created_at=user.created_at,
    )


def _channel_to_out(channel: Channel) -> ChannelOut:
    return ChannelOut(
        id=str(channel.id),
        workspace_id=channel.workspace_id,
        name=channel.name,
        slug=channel.slug,
        topic=channel.topic,
        description=channel.description,
        is_private=channel.is_private,
        channel_type=channel.channel_type,
        member_ids=channel.member_ids,
        created_by=channel.created_by,
        created_at=channel.created_at,
    )


def _message_to_out(msg: Message) -> MessageOut:
    return MessageOut(
        id=str(msg.id),
        workspace_id=msg.workspace_id,
        channel_id=msg.channel_id,
        author_id=msg.author_id,
        body=msg.body,
        thread_root_id=msg.thread_root_id,
        attachments=msg.attachments,
        reactions=msg.reactions,
        edited_at=msg.edited_at,
        created_at=msg.created_at,
    )


@router.get("/health", response_model=HealthOut, tags=["health"])
async def health_check() -> HealthOut:
    mongo_status = "error"
    redis_status = "error"

    if clients.mongo_client is not None:
        try:
            await clients.mongo_client.admin.command("ping")
            mongo_status = "ok"
        except Exception:
            mongo_status = "error"

    if clients.redis_client is not None:
        try:
            await clients.redis_client.ping()
            redis_status = "ok"
        except Exception:
            redis_status = "error"

    overall = "ok" if mongo_status == "ok" and redis_status == "ok" else "degraded"
    return HealthOut(status=overall, mongodb=mongo_status, redis=redis_status)


@router.get("/api/v1/workspaces", response_model=list[WorkspaceOut], tags=["workspaces"])
async def list_workspaces() -> list[WorkspaceOut]:
    workspaces = await Workspace.find_all().sort("name").to_list()
    return [_ws_to_out(ws) for ws in workspaces]


@router.get("/api/v1/workspaces/{slug}", response_model=WorkspaceOut, tags=["workspaces"])
async def get_workspace(slug: str) -> WorkspaceOut:
    ws = await Workspace.find_one(Workspace.slug == slug)
    if ws is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    return _ws_to_out(ws)


@router.get(
    "/api/v1/workspaces/{workspace_id}/members",
    response_model=list[WorkspaceMemberOut],
    tags=["members"],
)
async def list_members(workspace_id: str) -> list[WorkspaceMemberOut]:
    members = await member_repo.find_many(workspace_id)
    user_oids = []
    for member in members:
        with suppress(Exception):
            user_oids.append(PydanticObjectId(member.user_id))
    users = await User.find({"_id": {"$in": user_oids}}).to_list() if user_oids else []
    users_by_id = {str(u.id): _user_to_out(u) for u in users}

    return [
        WorkspaceMemberOut(
            id=str(m.id),
            workspace_id=m.workspace_id,
            user_id=m.user_id,
            role=m.role,
            title=m.title,
            joined_at=m.joined_at,
            user=users_by_id.get(m.user_id),
        )
        for m in members
    ]


@router.get(
    "/api/v1/workspaces/{workspace_id}/channels",
    response_model=list[ChannelOut],
    tags=["channels"],
)
async def list_channels(workspace_id: str) -> list[ChannelOut]:
    channels = await channel_repo.find_many(workspace_id, sort="name")
    return [_channel_to_out(ch) for ch in channels]


@router.post(
    "/api/v1/workspaces/{workspace_id}/channels",
    response_model=ChannelOut,
    status_code=status.HTTP_201_CREATED,
    tags=["channels"],
)
async def create_channel(workspace_id: str, payload: CreateChannelIn) -> ChannelOut:
    slug = _slugify(payload.name)
    existing = await channel_repo.find_one(workspace_id, {"slug": slug})
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Channel '{slug}' already exists in workspace",
        )
    channel = Channel(
        workspace_id=workspace_id,
        name=payload.name.strip(),
        slug=slug,
        topic=payload.topic,
        description=payload.description,
        is_private=payload.is_private,
        channel_type="private" if payload.is_private else "public",
        member_ids=payload.member_ids,
        created_by=payload.created_by,
    )
    created = await channel_repo.insert(workspace_id, channel)
    return _channel_to_out(created)


@router.get(
    "/api/v1/workspaces/{workspace_id}/channels/{channel_id}/messages",
    response_model=PaginatedOut[MessageOut],
    tags=["messages"],
)
async def list_messages(
    workspace_id: str,
    channel_id: str,
    limit: int = Query(default=50, ge=1, le=200),
) -> PaginatedOut[MessageOut]:
    channel = await channel_repo.get_by_id(workspace_id, channel_id)
    if channel is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found")

    items = await message_repo.find_many(
        workspace_id,
        {"channel_id": channel_id},
        sort="created_at",
        limit=limit,
    )
    total = await message_repo.count(workspace_id, {"channel_id": channel_id})
    return PaginatedOut[MessageOut](
        items=[_message_to_out(m) for m in items],
        total=total,
        limit=limit,
        cursor=str(items[-1].id) if items else None,
    )


@router.post(
    "/api/v1/workspaces/{workspace_id}/channels/{channel_id}/messages",
    response_model=MessageOut,
    status_code=status.HTTP_201_CREATED,
    tags=["messages"],
)
async def create_message(
    workspace_id: str,
    channel_id: str,
    payload: CreateMessageIn,
) -> MessageOut:
    channel = await channel_repo.get_by_id(workspace_id, channel_id)
    if channel is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found")

    message = Message(
        workspace_id=workspace_id,
        channel_id=channel_id,
        author_id=payload.author_id,
        body=payload.body,
        thread_root_id=payload.thread_root_id,
        attachments=payload.attachments,
    )
    created = await message_repo.insert(workspace_id, message)
    out = _message_to_out(created)

    if clients.redis_client is not None:
        event = {
            "type": "message.created",
            "workspace_id": workspace_id,
            "message": out.model_dump(mode="json"),
        }
        await clients.redis_client.publish(f"ws:workspace:{workspace_id}", json.dumps(event))

    if clients.arq_pool is not None:
        await clients.arq_pool.enqueue_job(
            "index_message_in_search",
            workspace_id,
            str(created.id),
        )

    return out


@router.websocket("/ws/{workspace_id}")
async def workspace_websocket(websocket: WebSocket, workspace_id: str) -> None:
    await websocket.accept()
    connection_id = str(uuid4())
    await websocket.send_json(
        {
            "type": "ws.ready",
            "workspace_id": workspace_id,
            "connection_id": connection_id,
        }
    )

    pubsub = None
    listener_task: asyncio.Task[None] | None = None

    if clients.redis_client is not None:
        pubsub = clients.redis_client.pubsub()
        await pubsub.subscribe(f"ws:workspace:{workspace_id}")

        async def _forward_pubsub() -> None:
            assert pubsub is not None
            async for raw_msg in pubsub.listen():
                if raw_msg.get("type") == "message":
                    data = raw_msg.get("data")
                    if isinstance(data, str):
                        await websocket.send_text(data)

        listener_task = asyncio.create_task(_forward_pubsub())

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                frame = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_json({"type": "ws.error", "message": "Invalid JSON frame"})
                continue

            frame_type = frame.get("type")
            if frame_type == "ws.ping":
                await websocket.send_json(
                    {
                        "type": "ws.pong",
                        "timestamp": datetime.now(UTC).isoformat(),
                    }
                )
            elif (
                frame_type in {"typing.start", "typing.stop", "presence.update"}
                and clients.redis_client is not None
            ):
                frame["workspace_id"] = workspace_id
                await clients.redis_client.publish(
                    f"ws:workspace:{workspace_id}",
                    json.dumps(frame),
                )
    except WebSocketDisconnect:
        pass
    finally:
        if listener_task is not None:
            listener_task.cancel()
            with suppress(asyncio.CancelledError):
                await listener_task
        if pubsub is not None:
            await pubsub.unsubscribe(f"ws:workspace:{workspace_id}")
            await pubsub.aclose()
