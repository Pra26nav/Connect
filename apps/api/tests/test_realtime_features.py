from collections.abc import Iterator
from typing import Any

import fakeredis.aioredis
import pytest
from connect_api import db as db_module
from connect_api.main import create_app
from connect_api.models import Channel, Membership, Message, Reaction, User, Workspace
from connect_api.security import hash_password
from connect_api.ws.gateway import PRESENCE_TTL_SECONDS, presence_redis_key
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient


def _recv_non_presence(ws: Any) -> dict[str, Any]:
    while True:
        frame = ws.receive_json()
        if frame.get("type") != "presence.update":
            return frame


class _CompatMockClient(AsyncMongoMockClient):
    def __getitem__(self, name: str) -> Any:
        database = super().__getitem__(name)
        orig_list = database.list_collection_names
        orig_get_collection = database.get_collection
        orig_create = database.create_collection

        async def _compat_list(*args: object, **kwargs: object) -> list[str]:
            kwargs.pop("authorizedCollections", None)
            kwargs.pop("nameOnly", None)
            return await orig_list(*args, **kwargs)

        async def _compat_create(name: str, *args: object, **kwargs: object) -> object:
            kwargs.pop("timeseries", None)
            kwargs.pop("expireAfterSeconds", None)
            await orig_create(name, *args, **kwargs)
            return _compat_get_collection(name)

        def _compat_get_collection(name: str, *args: object, **kwargs: object) -> object:
            col = orig_get_collection(name, *args, **kwargs)
            orig_create_indexes = col.create_indexes

            async def _compat_create_indexes(
                indexes: list[object], *cargs: object, **ckwargs: object
            ) -> object:
                filtered = [
                    idx
                    for idx in indexes
                    if not getattr(idx, "document", {}).get("partialFilterExpression")
                ]
                if not filtered:
                    return []
                return await orig_create_indexes(filtered, *cargs, **ckwargs)

            col.create_indexes = _compat_create_indexes  # type: ignore[method-assign]
            return col

        database.list_collection_names = _compat_list  # type: ignore[method-assign]
        database.create_collection = _compat_create  # type: ignore[method-assign]
        database.get_collection = _compat_get_collection  # type: ignore[method-assign]
        return database


@pytest.fixture
def rt_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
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


def _seed(client: TestClient) -> dict[str, str]:
    async def _run() -> dict[str, str]:
        ws = await Workspace(slug="acme", name="Acme Corp", plan="pro").insert()
        alice = await User(
            email="alice@acme.test",
            username="alice",
            display_name="Alice",
            password_hash=hash_password("StrongPass123!"),
        ).insert()
        carol = await User(
            email="carol@acme.test",
            username="carol",
            display_name="Carol",
            password_hash=hash_password("StrongPass123!"),
        ).insert()
        await Membership(workspace_id=str(ws.id), user_id=str(alice.id), role="owner").insert()
        await Membership(workspace_id=str(ws.id), user_id=str(carol.id), role="member").insert()
        ch = await Channel(
            workspace_id=str(ws.id),
            name="general",
            slug="general",
            channel_type="public",
            is_private=False,
            created_by=str(alice.id),
        ).insert()
        return {
            "ws_id": str(ws.id),
            "ch_id": str(ch.id),
            "alice_id": str(alice.id),
            "carol_id": str(carol.id),
        }

    assert client.portal is not None
    ids = client.portal.call(_run)
    token_a = client.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "alice@acme.test", "password": "StrongPass123!"},
    ).json()["access_token"]
    token_c = client.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "carol@acme.test", "password": "StrongPass123!"},
    ).json()["access_token"]
    return {**ids, "token_a": token_a, "token_c": token_c}


def test_threads_reactions_edit_and_soft_delete(rt_client: TestClient) -> None:
    ctx = _seed(rt_client)
    ch_id = ctx["ch_id"]
    headers_a = {"X-Workspace-Slug": "acme", "Authorization": f"Bearer {ctx['token_a']}"}
    headers_c = {"X-Workspace-Slug": "acme", "Authorization": f"Bearer {ctx['token_c']}"}

    # Create root message and two thread replies
    root_res = rt_client.post(
        f"/api/v1/channels/{ch_id}/messages",
        headers=headers_a,
        json={"text": "Root discussion"},
    )
    assert root_res.status_code == 201
    root_id = root_res.json()["id"]

    with rt_client.websocket_connect(f"/ws?token={ctx['token_c']}") as ws_c:
        assert ws_c.receive_json()["type"] == "ws.ready"
        ws_c.send_json({"type": "channel.subscribe", "channel_id": ch_id})
        assert _recv_non_presence(ws_c)["type"] == "channel.subscribed"

        r1 = rt_client.post(
            f"/api/v1/channels/{ch_id}/messages",
            headers=headers_a,
            json={"text": "Reply 1", "thread_root_id": root_id},
        )
        assert r1.status_code == 201
        ev1 = _recv_non_presence(ws_c)
        assert ev1["type"] == "message.created"
        assert ev1["message"]["thread_root_id"] == root_id

        r2 = rt_client.post(
            f"/api/v1/channels/{ch_id}/messages",
            headers=headers_c,
            json={"text": "Reply 2", "thread_root_id": root_id},
        )
        assert r2.status_code == 201
        ev2 = _recv_non_presence(ws_c)
        assert ev2["type"] == "message.created"

        # Main feed excludes replies and has atomic reply_count == 2 on root
        main_feed = rt_client.get(
            f"/api/v1/channels/{ch_id}/messages",
            headers=headers_a,
        ).json()["items"]
        assert len(main_feed) == 1
        assert main_feed[0]["id"] == root_id
        assert main_feed[0]["reply_count"] == 2

        # Thread feed returns the 2 replies
        thread_feed = rt_client.get(
            f"/api/v1/channels/{ch_id}/messages?thread_root_id={root_id}",
            headers=headers_a,
        ).json()["items"]
        assert len(thread_feed) == 2

        # Toggle reactions: Alice adds 🚀, Carol adds 🚀 -> count 2; Alice removes -> count 1
        t1 = rt_client.post(
            f"/api/v1/channels/{ch_id}/messages/{root_id}/reactions",
            headers=headers_a,
            json={"emoji": "🚀"},
        )
        assert t1.status_code == 200
        assert t1.json()["active"] is True
        assert t1.json()["reactions"] == {"🚀": 1}
        rx_ev1 = _recv_non_presence(ws_c)
        assert rx_ev1["type"] == "reaction.updated"
        assert rx_ev1["reactions"] == {"🚀": 1}

        t2 = rt_client.post(
            f"/api/v1/channels/{ch_id}/messages/{root_id}/reactions",
            headers=headers_c,
            json={"emoji": "🚀"},
        )
        assert t2.json()["reactions"] == {"🚀": 2}
        assert _recv_non_presence(ws_c)["reactions"] == {"🚀": 2}

        t3 = rt_client.post(
            f"/api/v1/channels/{ch_id}/messages/{root_id}/reactions",
            headers=headers_a,
            json={"emoji": "🚀"},
        )
        assert t3.json()["active"] is False
        assert t3.json()["reactions"] == {"🚀": 1}
        assert _recv_non_presence(ws_c)["reactions"] == {"🚀": 1}

        async def _count_reactions() -> int:
            return await Reaction.find(
                {"workspace_id": ctx["ws_id"], "message_id": root_id}
            ).count()

        assert rt_client.portal is not None
        assert rt_client.portal.call(_count_reactions) == 1

        # Edit and soft-delete
        edit_res = rt_client.patch(
            f"/api/v1/channels/{ch_id}/messages/{root_id}",
            headers=headers_a,
            json={"text": "Root discussion (updated)"},
        )
        assert edit_res.status_code == 200
        assert edit_res.json()["text"] == "Root discussion (updated)"
        assert _recv_non_presence(ws_c)["type"] == "message.updated"

        del_res = rt_client.delete(
            f"/api/v1/channels/{ch_id}/messages/{root_id}",
            headers=headers_a,
        )
        assert del_res.status_code == 204
        del_ev = _recv_non_presence(ws_c)
        assert del_ev["type"] == "message.deleted"
        assert del_ev["message_id"] == root_id

        async def _get_soft_deleted() -> Message | None:
            return await Message.get(root_id)

        deleted_doc = rt_client.portal.call(_get_soft_deleted)
        assert deleted_doc is not None
        assert deleted_doc.is_deleted is True
        assert deleted_doc.deleted_at is not None


def test_redis_only_presence_ttl_and_3s_throttled_typing(rt_client: TestClient) -> None:
    ctx = _seed(rt_client)
    ws_id = ctx["ws_id"]
    ch_id = ctx["ch_id"]
    alice_id = ctx["alice_id"]

    with (
        rt_client.websocket_connect(f"/ws?token={ctx['token_a']}") as ws_a,
        rt_client.websocket_connect(f"/ws?token={ctx['token_c']}") as ws_c,
    ):
        assert ws_a.receive_json()["type"] == "ws.ready"
        assert ws_c.receive_json()["type"] == "ws.ready"

        # Drain initial presence frames on ws_c until online
        ws_a.send_json({"type": "presence.heartbeat", "status": "away"})

        seen_away = False
        for _ in range(5):
            frame = ws_c.receive_json()
            if frame.get("type") == "presence.update" and frame.get("status") == "away":
                seen_away = True
                break
        assert seen_away

        # Verify Redis key presence:{workspace_id}:{user_id} with 45s TTL
        async def _check_presence_redis() -> tuple[str | None, int]:
            assert db_module.clients.redis_client is not None
            key = presence_redis_key(ws_id, alice_id)
            val = await db_module.clients.redis_client.get(key)
            ttl = await db_module.clients.redis_client.ttl(key)
            return val, ttl

        assert rt_client.portal is not None
        val, ttl = rt_client.portal.call(_check_presence_redis)
        assert val == "away"
        assert 0 < ttl <= PRESENCE_TTL_SECONDS

        # REST presence endpoint reads from Redis only
        pres_res = rt_client.get(
            "/api/v1/presence",
            headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {ctx['token_c']}"},
        )
        assert pres_res.status_code == 200
        assert pres_res.json()["statuses"][alice_id] == "away"

        # Subscribe both to channel and test 3s throttled typing.start over Redis Pub/Sub
        ws_a.send_json({"type": "channel.subscribe", "channel_id": ch_id})
        ws_c.send_json({"type": "channel.subscribe", "channel_id": ch_id})
        assert _recv_non_presence(ws_a)["type"] == "channel.subscribed"
        assert _recv_non_presence(ws_c)["type"] == "channel.subscribed"

        ws_a.send_json({"type": "typing.start", "channel_id": ch_id})
        ws_a.send_json({"type": "typing.start", "channel_id": ch_id})  # throttled!
        ws_a.send_json({"type": "typing.stop", "channel_id": ch_id})

        t_start = _recv_non_presence(ws_c)
        t_stop = _recv_non_presence(ws_c)
        assert t_start["type"] == "typing.start"
        assert t_start["user_id"] == alice_id
        assert t_stop["type"] == "typing.stop"
        assert t_stop["user_id"] == alice_id
