from datetime import UTC, datetime
from uuid import uuid4

import jwt
import orjson
from beanie import PydanticObjectId
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from tenant_core import TenantScopedRepository

from connect_api.db import clients
from connect_api.models import Channel, ChannelMember, Membership
from connect_api.security import Permission, decode_access_token, has_permission
from connect_api.ws.messages import get_missed_messages, send_channel_message
from connect_api.ws.pubsub import ConnectionSession, PubSubRoomManager, room_key

ws_router = APIRouter()
room_manager = PubSubRoomManager(redis_getter=lambda: clients.redis_client)

membership_repo = TenantScopedRepository(Membership)
channel_repo = TenantScopedRepository(Channel)
channel_member_repo = TenantScopedRepository(ChannelMember)


def _extract_ws_token(websocket: WebSocket) -> str | None:
    auth_header = websocket.headers.get("authorization")
    if auth_header:
        parts = auth_header.split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            return parts[1].strip()
    query_token = websocket.query_params.get("token")
    if query_token and query_token.strip():
        return query_token.strip()
    return None


async def _authenticate_websocket(websocket: WebSocket) -> ConnectionSession | None:
    token = _extract_ws_token(websocket)
    if not token:
        await websocket.close(code=4401, reason="Missing bearer token")
        return None

    try:
        claims = decode_access_token(token)
    except jwt.PyJWTError:
        await websocket.close(code=4401, reason="Invalid or expired token")
        return None

    resolved_workspace_id = getattr(websocket.state, "workspace_id", None)
    if resolved_workspace_id is not None and claims.workspace_id != resolved_workspace_id:
        await websocket.close(code=4403, reason="Workspace mismatch")
        return None

    membership = await membership_repo.find_one(
        claims.workspace_id,
        {"user_id": claims.user_id},
    )
    if membership is None:
        await websocket.close(code=4403, reason="User is not a workspace member")
        return None

    return ConnectionSession(
        connection_id=str(uuid4()),
        workspace_id=claims.workspace_id,
        user_id=claims.user_id,
        role=membership.role,
        websocket=websocket,
    )


async def _verify_channel_access(
    session: ConnectionSession,
    channel_id: str,
) -> tuple[Channel | None, tuple[str, str] | None]:
    try:
        PydanticObjectId(channel_id)
    except Exception:
        return None, ("INVALID_CHANNEL_ID", "Invalid channel_id")

    channel = await channel_repo.get_by_id(session.workspace_id, channel_id)
    if channel is None:
        return None, ("CHANNEL_NOT_FOUND", "Channel not found in workspace")

    if channel.channel_type != "public" or channel.is_private or session.role == "guest":
        member = await channel_member_repo.find_one(
            session.workspace_id,
            {"channel_id": channel_id, "user_id": session.user_id},
        )
        if member is None:
            return None, ("CHANNEL_FORBIDDEN", "You do not have access to this channel")

    return channel, None


async def _replay_channel(
    session: ConnectionSession,
    channel_id: str,
    last_seq: int,
) -> None:
    missed = await get_missed_messages(
        workspace_id=session.workspace_id,
        channel_id=channel_id,
        last_seq=last_seq,
    )
    latest_seq = last_seq
    for msg in missed:
        latest_seq = msg.seq
        await session.send_json(
            {
                "type": "message.created",
                "workspace_id": session.workspace_id,
                "channel_id": channel_id,
                "replayed": True,
                "message": msg.model_dump(mode="json"),
            }
        )
    await session.send_json(
        {
            "type": "channel.catchup_complete",
            "workspace_id": session.workspace_id,
            "channel_id": channel_id,
            "last_seq": latest_seq,
            "replayed_count": len(missed),
        }
    )


@ws_router.websocket("/ws")
async def websocket_gateway(websocket: WebSocket) -> None:
    session = await _authenticate_websocket(websocket)
    if session is None:
        return

    await websocket.accept()
    await session.send_json(
        {
            "type": "ws.ready",
            "workspace_id": session.workspace_id,
            "user_id": session.user_id,
            "connection_id": session.connection_id,
        }
    )

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                frame = orjson.loads(raw)
            except orjson.JSONDecodeError:
                await session.send_json(
                    {"type": "ws.error", "code": "INVALID_JSON", "message": "Invalid JSON frame"}
                )
                continue

            if not isinstance(frame, dict):
                await session.send_json(
                    {"type": "ws.error", "code": "INVALID_FRAME", "message": "Expected JSON object"}
                )
                continue

            if "workspace_id" in frame and frame["workspace_id"] != session.workspace_id:
                await session.send_json(
                    {
                        "type": "ws.error",
                        "code": "TENANT_MISMATCH",
                        "message": "Cannot target a different workspace",
                    }
                )
                continue

            frame_type = frame.get("type")

            if frame_type == "ws.ping":
                await session.send_json(
                    {
                        "type": "ws.pong",
                        "timestamp": datetime.now(UTC).isoformat(),
                    }
                )
            elif frame_type == "channel.subscribe":
                channel_id = frame.get("channel_id")
                if not isinstance(channel_id, str) or not channel_id:
                    await session.send_json(
                        {
                            "type": "ws.error",
                            "code": "INVALID_CHANNEL_ID",
                            "message": "channel_id is required",
                        }
                    )
                    continue

                channel, err = await _verify_channel_access(session, channel_id)
                if err is not None or channel is None:
                    code, msg = err or ("CHANNEL_NOT_FOUND", "Channel not found")
                    await session.send_json(
                        {
                            "type": "ws.error",
                            "code": code,
                            "message": msg,
                            "channel_id": channel_id,
                        }
                    )
                    continue

                await room_manager.subscribe(session, session.workspace_id, channel_id)
                await session.send_json(
                    {
                        "type": "channel.subscribed",
                        "workspace_id": session.workspace_id,
                        "channel_id": channel_id,
                        "last_seq": channel.last_seq,
                    }
                )

                last_seq = frame.get("last_seq")
                if isinstance(last_seq, int) and not isinstance(last_seq, bool) and last_seq >= 0:
                    await _replay_channel(session, channel_id, last_seq)

            elif frame_type == "channel.unsubscribe":
                channel_id = frame.get("channel_id")
                if isinstance(channel_id, str) and channel_id:
                    await room_manager.unsubscribe(session, session.workspace_id, channel_id)
                    await session.send_json(
                        {
                            "type": "channel.unsubscribed",
                            "workspace_id": session.workspace_id,
                            "channel_id": channel_id,
                        }
                    )

            elif frame_type == "channel.catchup":
                channel_id = frame.get("channel_id")
                last_seq = frame.get("last_seq")
                if (
                    not isinstance(channel_id, str)
                    or not channel_id
                    or not isinstance(last_seq, int)
                    or isinstance(last_seq, bool)
                    or last_seq < 0
                ):
                    await session.send_json(
                        {
                            "type": "ws.error",
                            "code": "INVALID_CATCHUP",
                            "message": "channel_id and non-negative integer last_seq are required",
                        }
                    )
                    continue

                _, err = await _verify_channel_access(session, channel_id)
                if err is not None:
                    code, msg = err
                    await session.send_json(
                        {
                            "type": "ws.error",
                            "code": code,
                            "message": msg,
                            "channel_id": channel_id,
                        }
                    )
                    continue

                await _replay_channel(session, channel_id, last_seq)

            elif frame_type == "message.send":
                if not has_permission(session.role, Permission.MESSAGE_SEND):
                    await session.send_json(
                        {
                            "type": "ws.error",
                            "code": "FORBIDDEN",
                            "message": "Missing message:send permission",
                        }
                    )
                    continue

                channel_id = frame.get("channel_id")
                text = frame.get("text")
                client_msg_id = frame.get("client_msg_id")
                thread_root_id = frame.get("thread_root_id")

                if not isinstance(channel_id, str) or not channel_id:
                    await session.send_json(
                        {
                            "type": "ws.error",
                            "code": "INVALID_CHANNEL_ID",
                            "message": "channel_id is required",
                        }
                    )
                    continue
                if not isinstance(text, str) or not text.strip():
                    await session.send_json(
                        {
                            "type": "ws.error",
                            "code": "INVALID_MESSAGE",
                            "message": "text must be a non-empty string",
                        }
                    )
                    continue
                if client_msg_id is not None and (
                    not isinstance(client_msg_id, str) or not client_msg_id.strip()
                ):
                    await session.send_json(
                        {
                            "type": "ws.error",
                            "code": "INVALID_CLIENT_MSG_ID",
                            "message": "client_msg_id must be a non-empty string",
                        }
                    )
                    continue

                _, err = await _verify_channel_access(session, channel_id)
                if err is not None:
                    code, msg = err
                    await session.send_json(
                        {
                            "type": "ws.error",
                            "code": code,
                            "message": msg,
                            "channel_id": channel_id,
                        }
                    )
                    continue

                out, deduplicated = await send_channel_message(
                    workspace_id=session.workspace_id,
                    channel_id=channel_id,
                    author_id=session.user_id,
                    text=text,
                    room_manager=room_manager,
                    client_msg_id=client_msg_id,
                    thread_root_id=thread_root_id if isinstance(thread_root_id, str) else None,
                )
                await session.send_json(
                    {
                        "type": "message.ack",
                        "client_msg_id": client_msg_id,
                        "message": out.model_dump(mode="json"),
                        "deduplicated": deduplicated,
                    }
                )

            elif frame_type in {"typing.start", "typing.stop"}:
                channel_id = frame.get("channel_id")
                if isinstance(channel_id, str) and room_key(
                    session.workspace_id, channel_id
                ) in session.rooms:
                    await room_manager.publish(
                        session.workspace_id,
                        channel_id,
                        {
                            "type": frame_type,
                            "workspace_id": session.workspace_id,
                            "channel_id": channel_id,
                            "user_id": session.user_id,
                        },
                    )

            else:
                await session.send_json(
                    {
                        "type": "ws.error",
                        "code": "UNKNOWN_FRAME",
                        "message": f"Unsupported frame type: {frame_type!r}",
                    }
                )
    except WebSocketDisconnect:
        pass
    finally:
        await room_manager.disconnect(session)
