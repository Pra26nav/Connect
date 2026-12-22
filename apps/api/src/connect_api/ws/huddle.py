import asyncio
from datetime import UTC, datetime
from typing import Any

import orjson

from connect_api.config import get_settings
from connect_api.db import clients
from connect_api.ws.pubsub import ConnectionSession, PubSubRoomManager

HUDDLE_TTL_SECONDS = 3600


class HuddleFullError(Exception):
    def __init__(self, max_participants: int) -> None:
        self.max_participants = max_participants
        super().__init__(f"Huddle is full (maximum {max_participants} participants)")


class HuddleNotJoinedError(Exception):
    pass


class HuddleTargetError(Exception):
    pass


def huddle_redis_key(workspace_id: str, channel_id: str) -> str:
    return f"huddle:{workspace_id}:{channel_id}"


def _public_participant(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "user_id": str(raw["user_id"]),
        "muted": bool(raw.get("muted", False)),
        "speaking": bool(raw.get("speaking", False)),
        "joined_at": str(raw["joined_at"]),
    }


class HuddleManager:
    """Ephemeral per-channel audio huddle membership & WebRTC signaling coordinator."""

    def __init__(self, room_manager: PubSubRoomManager) -> None:
        self._room_manager = room_manager
        self._local_huddles: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
        self._session_huddles: dict[str, set[tuple[str, str]]] = {}
        self._lock = asyncio.Lock()

    async def _read_raw(self, workspace_id: str, channel_id: str) -> dict[str, dict[str, Any]]:
        redis_client = clients.redis_client
        if redis_client is not None:
            raw_map = await redis_client.hgetall(huddle_redis_key(workspace_id, channel_id))
            parsed: dict[str, dict[str, Any]] = {}
            for uid, raw_val in raw_map.items():
                uid_str = uid.decode("utf-8") if isinstance(uid, bytes) else str(uid)
                val_bytes = raw_val.encode("utf-8") if isinstance(raw_val, str) else raw_val
                try:
                    item = orjson.loads(val_bytes)
                    if isinstance(item, dict) and item.get("user_id"):
                        parsed[uid_str] = item
                except orjson.JSONDecodeError:
                    continue
            return parsed

        return {
            uid: dict(data)
            for uid, data in self._local_huddles.get((workspace_id, channel_id), {}).items()
        }

    async def _write_participant(
        self, workspace_id: str, channel_id: str, user_id: str, data: dict[str, Any]
    ) -> None:
        redis_client = clients.redis_client
        if redis_client is not None:
            key = huddle_redis_key(workspace_id, channel_id)
            await redis_client.hset(key, user_id, orjson.dumps(data).decode("utf-8"))
            await redis_client.expire(key, HUDDLE_TTL_SECONDS)
            return

        room = self._local_huddles.setdefault((workspace_id, channel_id), {})
        room[user_id] = dict(data)

    async def _delete_participant(
        self, workspace_id: str, channel_id: str, user_id: str
    ) -> None:
        redis_client = clients.redis_client
        if redis_client is not None:
            key = huddle_redis_key(workspace_id, channel_id)
            await redis_client.hdel(key, user_id)
            return

        room = self._local_huddles.get((workspace_id, channel_id))
        if room is not None:
            room.pop(user_id, None)
            if not room:
                self._local_huddles.pop((workspace_id, channel_id), None)

    @staticmethod
    def _sorted_public(raw_map: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        ordered = sorted(raw_map.values(), key=lambda p: str(p.get("joined_at", "")))
        return [_public_participant(p) for p in ordered]

    async def get_participants(self, workspace_id: str, channel_id: str) -> list[dict[str, Any]]:
        raw_map = await self._read_raw(workspace_id, channel_id)
        return self._sorted_public(raw_map)

    async def join(
        self, session: ConnectionSession, channel_id: str, *, muted: bool = False
    ) -> list[dict[str, Any]]:
        settings = get_settings()
        max_participants = settings.huddle_max_participants

        async with self._lock:
            raw_map = await self._read_raw(session.workspace_id, channel_id)
            existing = raw_map.get(session.user_id)
            if existing is None and len(raw_map) >= max_participants:
                raise HuddleFullError(max_participants)

            joined_at = (
                str(existing["joined_at"])
                if existing and existing.get("joined_at")
                else datetime.now(UTC).isoformat()
            )
            participant = {
                "user_id": session.user_id,
                "muted": bool(muted),
                "speaking": False,
                "joined_at": joined_at,
                "connection_id": session.connection_id,
            }
            await self._write_participant(
                session.workspace_id, channel_id, session.user_id, participant
            )
            raw_map[session.user_id] = participant
            self._session_huddles.setdefault(session.connection_id, set()).add(
                (session.workspace_id, channel_id)
            )

        await self._room_manager.subscribe(session, session.workspace_id, channel_id)
        await self._room_manager.subscribe_huddle_signal(
            session, session.workspace_id, channel_id
        )

        participants = self._sorted_public(raw_map)
        await self._room_manager.publish(
            session.workspace_id,
            channel_id,
            {
                "type": "huddle.join",
                "workspace_id": session.workspace_id,
                "channel_id": channel_id,
                "user_id": session.user_id,
                "muted": bool(muted),
                "joined_at": joined_at,
            },
        )
        await session.send_json(
            {
                "type": "huddle.state",
                "workspace_id": session.workspace_id,
                "channel_id": channel_id,
                "participants": participants,
                "max_participants": max_participants,
                "ice_servers": settings.get_huddle_ice_servers(user_id=session.user_id),
            }
        )
        await self._room_manager.publish(
            session.workspace_id,
            channel_id,
            {
                "type": "huddle.state",
                "workspace_id": session.workspace_id,
                "channel_id": channel_id,
                "participants": participants,
                "max_participants": max_participants,
            },
        )
        return participants

    async def leave(
        self,
        session: ConnectionSession,
        channel_id: str,
        *,
        connection_id_must_match: bool = False,
    ) -> bool:
        settings = get_settings()
        async with self._lock:
            raw_map = await self._read_raw(session.workspace_id, channel_id)
            existing = raw_map.get(session.user_id)
            if existing is None:
                return False
            if (
                connection_id_must_match
                and existing.get("connection_id") != session.connection_id
            ):
                return False

            await self._delete_participant(session.workspace_id, channel_id, session.user_id)
            raw_map.pop(session.user_id, None)
            tracked = self._session_huddles.get(session.connection_id)
            if tracked is not None:
                tracked.discard((session.workspace_id, channel_id))
                if not tracked:
                    self._session_huddles.pop(session.connection_id, None)

        await self._room_manager.unsubscribe_huddle_signal(
            session, session.workspace_id, channel_id
        )

        participants = self._sorted_public(raw_map)
        await self._room_manager.publish(
            session.workspace_id,
            channel_id,
            {
                "type": "huddle.leave",
                "workspace_id": session.workspace_id,
                "channel_id": channel_id,
                "user_id": session.user_id,
            },
        )
        await self._room_manager.publish(
            session.workspace_id,
            channel_id,
            {
                "type": "huddle.state",
                "workspace_id": session.workspace_id,
                "channel_id": channel_id,
                "participants": participants,
                "max_participants": settings.huddle_max_participants,
            },
        )
        return True

    async def send_state_snapshot(self, session: ConnectionSession, channel_id: str) -> None:
        settings = get_settings()
        participants = await self.get_participants(session.workspace_id, channel_id)
        await session.send_json(
            {
                "type": "huddle.state",
                "workspace_id": session.workspace_id,
                "channel_id": channel_id,
                "participants": participants,
                "max_participants": settings.huddle_max_participants,
                "ice_servers": settings.get_huddle_ice_servers(user_id=session.user_id),
            }
        )

    async def update_state(
        self,
        session: ConnectionSession,
        channel_id: str,
        *,
        muted: bool | None = None,
        speaking: bool | None = None,
    ) -> list[dict[str, Any]]:
        settings = get_settings()
        async with self._lock:
            raw_map = await self._read_raw(session.workspace_id, channel_id)
            existing = raw_map.get(session.user_id)
            if existing is None:
                raise HuddleNotJoinedError("You are not in this channel's huddle")

            updated = dict(existing)
            if muted is not None:
                updated["muted"] = bool(muted)
                if updated["muted"]:
                    updated["speaking"] = False
            if speaking is not None and not updated.get("muted", False):
                updated["speaking"] = bool(speaking)

            await self._write_participant(
                session.workspace_id, channel_id, session.user_id, updated
            )
            raw_map[session.user_id] = updated

        participants = self._sorted_public(raw_map)
        await self._room_manager.publish(
            session.workspace_id,
            channel_id,
            {
                "type": "huddle.state",
                "workspace_id": session.workspace_id,
                "channel_id": channel_id,
                "participants": participants,
                "max_participants": settings.huddle_max_participants,
            },
        )
        return participants

    async def relay_signal(
        self,
        session: ConnectionSession,
        channel_id: str,
        target_user_id: str,
        frame_type: str,
        payload: dict[str, Any],
    ) -> None:
        raw_map = await self._read_raw(session.workspace_id, channel_id)
        if session.user_id not in raw_map:
            raise HuddleNotJoinedError("Join the channel huddle before sending signaling frames")
        if target_user_id == session.user_id or target_user_id not in raw_map:
            raise HuddleTargetError("Target user is not an active participant in this huddle")

        await self._room_manager.publish_huddle_signal(
            session.workspace_id,
            channel_id,
            target_user_id,
            {
                "type": frame_type,
                "workspace_id": session.workspace_id,
                "channel_id": channel_id,
                "from_user_id": session.user_id,
                "target_user_id": target_user_id,
                **payload,
            },
        )

    async def handle_disconnect(self, session: ConnectionSession) -> None:
        async with self._lock:
            joined_rooms = list(self._session_huddles.get(session.connection_id, ()))

        for workspace_id, channel_id in joined_rooms:
            if workspace_id == session.workspace_id:
                await self.leave(session, channel_id, connection_id_must_match=True)
