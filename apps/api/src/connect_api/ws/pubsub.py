import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

import orjson
from fastapi import WebSocket

from connect_api.models import WorkspaceRole

logger = logging.getLogger(__name__)


def room_key(workspace_id: str, channel_id: str) -> str:
    return f"ch:{workspace_id}:{channel_id}"


def presence_room_key(workspace_id: str) -> str:
    return f"presence_stream:{workspace_id}"


def huddle_signal_room_key(workspace_id: str, channel_id: str, user_id: str) -> str:
    return f"huddle_sig:{workspace_id}:{channel_id}:{user_id}"


@dataclass(eq=False)
class ConnectionSession:
    connection_id: str
    workspace_id: str
    user_id: str
    role: WorkspaceRole
    websocket: WebSocket
    rooms: set[str] = field(default_factory=set)
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def send_json(self, payload: dict[str, Any]) -> None:
        raw = orjson.dumps(payload).decode("utf-8")
        await self.send_text(raw)

    async def send_text(self, raw: str) -> None:
        async with self.send_lock:
            await self.websocket.send_text(raw)


class PubSubRoomManager:
    """Manages per-node Redis Pub/Sub subscriptions dynamically by active local rooms."""

    def __init__(self, redis_getter: Callable[[], Any | None]) -> None:
        self._redis_getter = redis_getter
        self._rooms: dict[str, set[ConnectionSession]] = {}
        self._lock = asyncio.Lock()
        self._pubsub: Any | None = None
        self._reader_task: asyncio.Task[None] | None = None

    @property
    def active_rooms(self) -> set[str]:
        return {r for r in self._rooms if r.startswith("ch:")}

    def room_size(self, workspace_id: str, channel_id: str) -> int:
        return len(self._rooms.get(room_key(workspace_id, channel_id), ()))

    def has_user_session(self, workspace_id: str, user_id: str) -> bool:
        sessions = self._rooms.get(presence_room_key(workspace_id), ())
        return any(s.user_id == user_id for s in sessions)

    async def subscribe_presence(self, session: ConnectionSession) -> str:
        return await self._add_to_room(session, presence_room_key(session.workspace_id))

    async def subscribe(
        self, session: ConnectionSession, workspace_id: str, channel_id: str
    ) -> str:
        if session.workspace_id != workspace_id:
            raise ValueError("Cannot subscribe session across workspaces")
        return await self._add_to_room(session, room_key(workspace_id, channel_id))

    async def subscribe_huddle_signal(
        self, session: ConnectionSession, workspace_id: str, channel_id: str
    ) -> str:
        if session.workspace_id != workspace_id:
            raise ValueError("Cannot subscribe huddle signaling across workspaces")
        return await self._add_to_room(
            session, huddle_signal_room_key(workspace_id, channel_id, session.user_id)
        )

    async def unsubscribe_huddle_signal(
        self, session: ConnectionSession, workspace_id: str, channel_id: str
    ) -> None:
        await self._remove_from_room(
            session, huddle_signal_room_key(workspace_id, channel_id, session.user_id)
        )

    async def _add_to_room(self, session: ConnectionSession, room: str) -> str:
        async with self._lock:
            sessions = self._rooms.get(room)
            is_new_room = sessions is None
            if sessions is None:
                sessions = set()
                self._rooms[room] = sessions
            sessions.add(session)
            session.rooms.add(room)

            if is_new_room:
                redis_client = self._redis_getter()
                if redis_client is not None:
                    if self._pubsub is None:
                        self._pubsub = redis_client.pubsub()
                    await self._pubsub.subscribe(room)
                    if self._reader_task is None or self._reader_task.done():
                        self._reader_task = asyncio.create_task(self._reader_loop())
        return room

    async def unsubscribe(
        self, session: ConnectionSession, workspace_id: str, channel_id: str
    ) -> None:
        await self._remove_from_room(session, room_key(workspace_id, channel_id))

    async def disconnect(self, session: ConnectionSession) -> None:
        for room in list(session.rooms):
            await self._remove_from_room(session, room)

    async def _remove_from_room(self, session: ConnectionSession, room: str) -> None:
        async with self._lock:
            session.rooms.discard(room)
            sessions = self._rooms.get(room)
            if sessions is None:
                return
            sessions.discard(session)
            if not sessions:
                del self._rooms[room]
                if self._pubsub is not None:
                    with suppress(Exception):
                        await self._pubsub.unsubscribe(room)
                if not self._rooms:
                    await self._stop_reader_locked()

    async def _stop_reader_locked(self) -> None:
        if self._reader_task is not None:
            self._reader_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._reader_task
            self._reader_task = None
        if self._pubsub is not None:
            with suppress(Exception):
                await self._pubsub.aclose()
            self._pubsub = None

    async def shutdown(self) -> None:
        async with self._lock:
            for room, sessions in self._rooms.items():
                for session in sessions:
                    session.rooms.discard(room)
            self._rooms.clear()
            await self._stop_reader_locked()

    async def publish(
        self, workspace_id: str, channel_id: str, event: dict[str, Any]
    ) -> None:
        await self._publish_room(room_key(workspace_id, channel_id), event)

    async def publish_presence(self, workspace_id: str, event: dict[str, Any]) -> None:
        await self._publish_room(presence_room_key(workspace_id), event)

    async def publish_huddle_signal(
        self, workspace_id: str, channel_id: str, target_user_id: str, event: dict[str, Any]
    ) -> None:
        await self._publish_room(
            huddle_signal_room_key(workspace_id, channel_id, target_user_id), event
        )

    async def _publish_room(self, room: str, event: dict[str, Any]) -> None:
        payload_bytes = orjson.dumps(event)
        redis_client = self._redis_getter()
        if redis_client is not None:
            await redis_client.publish(room, payload_bytes)
            return
        await self._dispatch_local(room, payload_bytes.decode("utf-8"))

    async def _reader_loop(self) -> None:
        while self._pubsub is not None:
            try:
                msg = await self._pubsub.get_message(
                    ignore_subscribe_messages=True,
                    timeout=0.05,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Error reading Redis Pub/Sub message")
                await asyncio.sleep(0.05)
                continue

            if msg is None:
                await asyncio.sleep(0.01)
                continue

            if msg.get("type") != "message":
                continue

            raw_channel = msg.get("channel")
            channel = (
                raw_channel.decode("utf-8")
                if isinstance(raw_channel, bytes)
                else str(raw_channel)
            )
            raw_data = msg.get("data")
            text = raw_data.decode("utf-8") if isinstance(raw_data, bytes) else str(raw_data)
            await self._dispatch_local(channel, text)

    async def _dispatch_local(self, room: str, payload_text: str) -> None:
        # Defense-in-depth: verify expected workspace_id (and target user_id for huddle frames)
        parts = room.split(":")
        room_workspace_id = parts[1] if len(parts) >= 2 else None
        room_target_user_id = parts[3] if parts[0] == "huddle_sig" and len(parts) == 4 else None

        sessions = list(self._rooms.get(room, ()))
        for session in sessions:
            if room_workspace_id is not None and session.workspace_id != room_workspace_id:
                continue
            if room_target_user_id is not None and session.user_id != room_target_user_id:
                continue
            try:
                await session.send_text(payload_text)
            except Exception:
                logger.debug("Failed sending frame to connection %s", session.connection_id)
