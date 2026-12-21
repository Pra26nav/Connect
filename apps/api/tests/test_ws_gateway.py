from collections.abc import Iterator
from typing import Any

import fakeredis.aioredis
import pytest
from connect_api import db as db_module
from connect_api.main import create_app
from connect_api.models import Channel, Membership, Message, User, Workspace
from connect_api.security import hash_password
from connect_api.ws import room_key, room_manager
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient
from starlette.websockets import WebSocketDisconnect


def _recv_non_presence(ws: Any) -> dict[str, Any]:
    while True:
        frame = ws.receive_json()
        if frame.get("type") != "presence.update":
            return frame


class _CompatMockClient(AsyncMongoMockClient):
    def __getitem__(self, name: str) -> Any:
        database = super().__getitem__(name)
        orig_list = database.list_collection_names
        orig_create = database.create_collection

        async def _compat_list(*args: object, **kwargs: object) -> list[str]:
            kwargs.pop("authorizedCollections", None)
            kwargs.pop("nameOnly", None)
            return await orig_list(*args, **kwargs)

        async def _compat_create(name: str, *args: object, **kwargs: object) -> object:
            kwargs.pop("timeseries", None)
            kwargs.pop("expireAfterSeconds", None)
            await orig_create(name, *args, **kwargs)
            return database.get_collection(name)

        database.list_collection_names = _compat_list  # type: ignore[method-assign]
        database.create_collection = _compat_create  # type: ignore[method-assign]
        return database


@pytest.fixture
def ws_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    async def _noop_pool(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(db_module, "AsyncIOMotorClient", lambda *_a, **_kw: _CompatMockClient())
    monkeypatch.setattr(
        db_module.Redis,
        "from_url",
        lambda *_a, **_kw: fakeredis.aioredis.FakeRedis(decode_responses=True),
    )
    monkeypatch.setattr(db_module, "create_pool", _noop_pool)

    app = create_app()
    with TestClient(app) as client:
        yield client


def _seed_ws_fixtures(client: TestClient) -> dict[str, Any]:
    async def _seed() -> dict[str, Any]:
        ws1 = await Workspace(slug="acme", name="Acme Corp", plan="pro").insert()
        ws2 = await Workspace(slug="globex", name="Globex Corp", plan="enterprise").insert()

        alice = await User(
            email="alice@acme.test",
            username="alice",
            display_name="Alice Acme",
            password_hash=hash_password("StrongPass123!"),
        ).insert()
        alice2 = await User(
            email="alice2@acme.test",
            username="alice2",
            display_name="Alice Two",
            password_hash=hash_password("StrongPass123!"),
        ).insert()
        bob = await User(
            email="bob@globex.test",
            username="bob",
            display_name="Bob Globex",
            password_hash=hash_password("StrongPass123!"),
        ).insert()

        await Membership(workspace_id=str(ws1.id), user_id=str(alice.id), role="owner").insert()
        await Membership(workspace_id=str(ws1.id), user_id=str(alice2.id), role="member").insert()
        await Membership(workspace_id=str(ws2.id), user_id=str(bob.id), role="owner").insert()

        ch1 = await Channel(
            workspace_id=str(ws1.id),
            name="general",
            slug="general",
            channel_type="public",
            is_private=False,
            created_by=str(alice.id),
        ).insert()
        ch2 = await Channel(
            workspace_id=str(ws2.id),
            name="globex-hq",
            slug="globex-hq",
            channel_type="public",
            is_private=False,
            created_by=str(bob.id),
        ).insert()
        return {
            "ws1_id": str(ws1.id),
            "ws2_id": str(ws2.id),
            "ch1_id": str(ch1.id),
            "ch2_id": str(ch2.id),
            "alice_id": str(alice.id),
            "bob_id": str(bob.id),
        }

    assert client.portal is not None
    ids = client.portal.call(_seed)

    token_a1 = client.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "alice@acme.test", "password": "StrongPass123!"},
    ).json()["access_token"]
    token_a2 = client.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "alice2@acme.test", "password": "StrongPass123!"},
    ).json()["access_token"]
    token_b = client.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "globex"},
        json={"email": "bob@globex.test", "password": "StrongPass123!"},
    ).json()["access_token"]

    return {**ids, "token_a1": token_a1, "token_a2": token_a2, "token_b": token_b}


def test_ws_handshake_requires_valid_jwt_and_matching_workspace(ws_client: TestClient) -> None:
    ctx = _seed_ws_fixtures(ws_client)

    with pytest.raises(WebSocketDisconnect) as missing_exc, ws_client.websocket_connect("/ws"):
        pass
    assert missing_exc.value.code == 4401

    with (
        pytest.raises(WebSocketDisconnect) as bad_exc,
        ws_client.websocket_connect("/ws?token=not-a-valid-jwt"),
    ):
        pass
    assert bad_exc.value.code == 4401

    with pytest.raises(WebSocketDisconnect) as cross_ws_exc, ws_client.websocket_connect(
        f"/ws?token={ctx['token_a1']}",
        headers={"X-Workspace-Slug": "globex"},
    ):
        pass
    assert cross_ws_exc.value.code == 4403

    with ws_client.websocket_connect(
        "/ws",
        headers={"Authorization": f"Bearer {ctx['token_a1']}"},
    ) as ws:
        ready = ws.receive_json()
        assert ready["type"] == "ws.ready"
        assert ready["workspace_id"] == ctx["ws1_id"]
        assert ready["user_id"] == ctx["alice_id"]


def test_ws_dynamic_pubsub_idempotency_and_catchup_replay(ws_client: TestClient) -> None:
    ctx = _seed_ws_fixtures(ws_client)
    ws1_id = ctx["ws1_id"]
    ch1_id = ctx["ch1_id"]
    expected_room = room_key(ws1_id, ch1_id)

    assert room_manager.active_rooms == set()

    with ws_client.websocket_connect(f"/ws?token={ctx['token_a1']}") as ws1:
        assert ws1.receive_json()["type"] == "ws.ready"

        ws1.send_json({"type": "channel.subscribe", "channel_id": ch1_id})
        sub1 = ws1.receive_json()
        assert sub1["type"] == "channel.subscribed"
        assert expected_room in room_manager.active_rooms
        assert room_manager.room_size(ws1_id, ch1_id) == 1

        with ws_client.websocket_connect(f"/ws?token={ctx['token_a2']}") as ws2:
            assert ws2.receive_json()["type"] == "ws.ready"
            ws2.send_json({"type": "channel.subscribe", "channel_id": ch1_id})
            assert ws2.receive_json()["type"] == "channel.subscribed"
            assert room_manager.room_size(ws1_id, ch1_id) == 2

            # Send message with client_msg_id -> atomic seq=1 + Pub/Sub fanout
            ws1.send_json(
                {
                    "type": "message.send",
                    "channel_id": ch1_id,
                    "client_msg_id": "cli-msg-001",
                    "text": "First realtime message",
                }
            )
            ack1 = _recv_non_presence(ws1)
            if ack1["type"] == "message.created":
                ev1 = ack1
                ack1 = _recv_non_presence(ws1)
            else:
                ev1 = _recv_non_presence(ws1)
            assert ack1["type"] == "message.ack"
            assert ack1["deduplicated"] is False
            assert ack1["message"]["seq"] == 1
            assert ev1["type"] == "message.created"
            assert ev1["message"]["client_msg_id"] == "cli-msg-001"

            ev2 = _recv_non_presence(ws2)
            assert ev2["type"] == "message.created"
            assert ev2["message"]["id"] == ack1["message"]["id"]
            assert ev2["message"]["seq"] == 1

            # Retry exact same client_msg_id -> deduplicated=True, no seq bump, no Pub/Sub dup
            ws1.send_json(
                {
                    "type": "message.send",
                    "channel_id": ch1_id,
                    "client_msg_id": "cli-msg-001",
                    "text": "First realtime message",
                }
            )
            dup_ack = _recv_non_presence(ws1)
            assert dup_ack["type"] == "message.ack"
            assert dup_ack["deduplicated"] is True
            assert dup_ack["message"]["id"] == ack1["message"]["id"]
            assert dup_ack["message"]["seq"] == 1

            # Send two more messages so channel has seq 1, 2, 3
            for idx, cid in [(2, "cli-msg-002"), (3, "cli-msg-003")]:
                ws1.send_json(
                    {
                        "type": "message.send",
                        "channel_id": ch1_id,
                        "client_msg_id": cid,
                        "text": f"Message {idx}",
                    }
                )
                first = _recv_non_presence(ws1)
                second = _recv_non_presence(ws1)
                ack = first if first["type"] == "message.ack" else second
                assert ack["message"]["seq"] == idx
                assert _recv_non_presence(ws2)["message"]["seq"] == idx

        # ws2 disconnected, ws1 still connected -> room remains subscribed
        assert room_manager.room_size(ws1_id, ch1_id) == 1
        assert expected_room in room_manager.active_rooms

    # All local sockets disconnected -> room unsubscribed from Redis Pub/Sub
    assert room_manager.active_rooms == set()

    # Verify MongoDB has exactly 3 messages (no duplicate inserted)
    async def _count_msgs() -> int:
        return await Message.find(
            {"workspace_id": ws1_id, "channel_id": ch1_id}
        ).count()

    assert ws_client.portal is not None
    assert ws_client.portal.call(_count_msgs) == 3

    # Reconnect with last_seq=1 -> replays seq 2 and seq 3 in order
    with ws_client.websocket_connect(f"/ws?token={ctx['token_a2']}") as ws_reconnected:
        assert ws_reconnected.receive_json()["type"] == "ws.ready"
        ws_reconnected.send_json(
            {"type": "channel.subscribe", "channel_id": ch1_id, "last_seq": 1}
        )
        assert ws_reconnected.receive_json()["type"] == "channel.subscribed"

        r1 = ws_reconnected.receive_json()
        r2 = ws_reconnected.receive_json()
        done = ws_reconnected.receive_json()

        assert r1["type"] == "message.created"
        assert r1["replayed"] is True
        assert r1["message"]["seq"] == 2

        assert r2["type"] == "message.created"
        assert r2["replayed"] is True
        assert r2["message"]["seq"] == 3

        assert done["type"] == "channel.catchup_complete"
        assert done["replayed_count"] == 2
        assert done["last_seq"] == 3

        # Explicit resume frame with last_seq=2 replays seq 3
        ws_reconnected.send_json({"type": "resume", "channel_id": ch1_id, "last_seq": 2})
        resumed = ws_reconnected.receive_json()
        resume_done = ws_reconnected.receive_json()
        assert resumed["type"] == "message.created"
        assert resumed["replayed"] is True
        assert resumed["message"]["seq"] == 3
        assert resume_done["type"] == "channel.catchup_complete"
        assert resume_done["replayed_count"] == 1
        assert resume_done["last_seq"] == 3


def test_ws_tenant_isolation_blocks_cross_workspace_subscribe_and_events(
    ws_client: TestClient,
) -> None:
    ctx = _seed_ws_fixtures(ws_client)
    ws2_id = ctx["ws2_id"]
    ch1_id = ctx["ch1_id"]
    ch2_id = ctx["ch2_id"]

    with (
        ws_client.websocket_connect(f"/ws?token={ctx['token_a1']}") as ws_a,
        ws_client.websocket_connect(f"/ws?token={ctx['token_b']}") as ws_b,
    ):
        assert ws_a.receive_json()["type"] == "ws.ready"
        assert ws_b.receive_json()["type"] == "ws.ready"

        # User A subscribes to Workspace 1 channel; User B subscribes to Workspace 2 channel
        ws_a.send_json({"type": "channel.subscribe", "channel_id": ch1_id})
        assert _recv_non_presence(ws_a)["type"] == "channel.subscribed"

        ws_b.send_json({"type": "channel.subscribe", "channel_id": ch2_id})
        assert _recv_non_presence(ws_b)["type"] == "channel.subscribed"

        # 1. User A cannot subscribe to Workspace 2's channel
        ws_a.send_json({"type": "channel.subscribe", "channel_id": ch2_id})
        err_sub = _recv_non_presence(ws_a)
        assert err_sub["type"] == "ws.error"
        assert err_sub["code"] == "CHANNEL_NOT_FOUND"
        assert room_manager.room_size(ws2_id, ch2_id) == 1

        # 2. User A cannot forge workspace_id in frame
        ws_a.send_json(
            {
                "type": "channel.subscribe",
                "workspace_id": ws2_id,
                "channel_id": ch2_id,
            }
        )
        err_forge = _recv_non_presence(ws_a)
        assert err_forge["type"] == "ws.error"
        assert err_forge["code"] == "TENANT_MISMATCH"

        # 3. User A cannot catch up or send messages into Workspace 2's channel
        ws_a.send_json({"type": "channel.catchup", "channel_id": ch2_id, "last_seq": 0})
        err_catchup = _recv_non_presence(ws_a)
        assert err_catchup["type"] == "ws.error"
        assert err_catchup["code"] == "CHANNEL_NOT_FOUND"

        ws_a.send_json(
            {
                "type": "message.send",
                "channel_id": ch2_id,
                "client_msg_id": "cross-ws-attack",
                "text": "Should never reach Globex",
            }
        )
        err_send = _recv_non_presence(ws_a)
        assert err_send["type"] == "ws.error"
        assert err_send["code"] == "CHANNEL_NOT_FOUND"

        # 4. User B sends a real event in Workspace 2 -> User B receives it, User A does not
        ws_b.send_json(
            {
                "type": "message.send",
                "channel_id": ch2_id,
                "client_msg_id": "globex-msg-1",
                "text": "Confidential Globex update",
            }
        )
        b_first = _recv_non_presence(ws_b)
        b_second = _recv_non_presence(ws_b)
        b_frames = {b_first["type"]: b_first, b_second["type"]: b_second}
        assert "message.ack" in b_frames
        assert "message.created" in b_frames
        assert b_frames["message.created"]["message"]["text"] == "Confidential Globex update"

        # Ping barrier on ws_a: next non-presence frame MUST be ws.pong, proving no ch2 event leaked
        ws_a.send_json({"type": "ws.ping"})
        pong = _recv_non_presence(ws_a)
        assert pong["type"] == "ws.pong"
