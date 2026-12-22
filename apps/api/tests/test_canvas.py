from collections.abc import Iterator
from typing import Any

import fakeredis
import fakeredis.aioredis
import pytest
from connect_api import db as db_module
from connect_api.main import create_app
from connect_api.models import Channel, ChannelCanvas, ChannelMember, Membership, User, Workspace
from connect_api.security import hash_password
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient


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


def _recv_until(ws: Any, predicate: Any, max_frames: int = 20) -> dict[str, Any]:
    for _ in range(max_frames):
        frame = ws.receive_json()
        if predicate(frame):
            return frame
    raise AssertionError("Timed out waiting for matching WS frame")


@pytest.fixture
def canvas_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    async def _noop_pool(*_args: object, **_kwargs: object) -> None:
        return None

    fake_server = fakeredis.FakeServer()
    monkeypatch.setattr(db_module, "AsyncIOMotorClient", lambda *_a, **_kw: _CompatMockClient())
    monkeypatch.setattr(
        db_module.Redis,
        "from_url",
        lambda *_a, **_kw: fakeredis.aioredis.FakeRedis(
            server=fake_server, decode_responses=True
        ),
    )
    monkeypatch.setattr(db_module, "create_pool", _noop_pool)

    app = create_app()
    with TestClient(app) as client:
        yield client


def _seed_canvas_fixtures(client: TestClient) -> dict[str, Any]:
    async def _seed() -> dict[str, Any]:
        ws1 = await Workspace(slug="acme", name="Acme Corp", plan="pro").insert()
        ws2 = await Workspace(slug="globex", name="Globex Corp", plan="enterprise").insert()

        alice = await User(
            email="alice@acme.test",
            username="alice",
            display_name="Alice Acme",
            password_hash=hash_password("StrongPass123!"),
        ).insert()
        carol = await User(
            email="carol@acme.test",
            username="carol",
            display_name="Carol Member",
            password_hash=hash_password("StrongPass123!"),
        ).insert()
        bob_g = await User(
            email="bob@globex.test",
            username="bobg",
            display_name="Bob Globex",
            password_hash=hash_password("StrongPass123!"),
        ).insert()

        await Membership(workspace_id=str(ws1.id), user_id=str(alice.id), role="owner").insert()
        await Membership(workspace_id=str(ws1.id), user_id=str(carol.id), role="member").insert()
        await Membership(workspace_id=str(ws2.id), user_id=str(bob_g.id), role="owner").insert()

        ch_pub = await Channel(
            workspace_id=str(ws1.id),
            name="general",
            slug="general",
            channel_type="public",
            is_private=False,
            created_by=str(alice.id),
        ).insert()
        ch_priv = await Channel(
            workspace_id=str(ws1.id),
            name="exec",
            slug="exec",
            channel_type="private",
            is_private=True,
            created_by=str(alice.id),
        ).insert()
        await ChannelMember(
            workspace_id=str(ws1.id),
            channel_id=str(ch_priv.id),
            user_id=str(alice.id),
        ).insert()

        return {
            "ws1_id": str(ws1.id),
            "ws2_id": str(ws2.id),
            "ch_pub_id": str(ch_pub.id),
            "ch_priv_id": str(ch_priv.id),
            "alice_id": str(alice.id),
            "carol_id": str(carol.id),
            "bob_g_id": str(bob_g.id),
        }

    assert client.portal is not None
    ids = client.portal.call(_seed)

    tok_a = client.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "alice@acme.test", "password": "StrongPass123!"},
    ).json()["access_token"]
    tok_c = client.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "carol@acme.test", "password": "StrongPass123!"},
    ).json()["access_token"]
    tok_b = client.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "globex"},
        json={"email": "bob@globex.test", "password": "StrongPass123!"},
    ).json()["access_token"]

    return {**ids, "tok_a": tok_a, "tok_c": tok_c, "tok_b": tok_b}


def test_canvas_model_index_starts_with_workspace_id() -> None:
    indexes = getattr(ChannelCanvas.Settings, "indexes", [])
    assert indexes
    for idx in indexes:
        first_key = next(iter(idx.document["key"].keys()))
        assert first_key == "workspace_id"


def test_canvas_optimistic_concurrency_locks_pubsub_and_isolation(
    canvas_client: TestClient,
) -> None:
    ctx = _seed_canvas_fixtures(canvas_client)
    ch_pub = ctx["ch_pub_id"]
    ch_priv = ctx["ch_priv_id"]
    alice_id = ctx["alice_id"]
    carol_id = ctx["carol_id"]

    headers_a = {"X-Workspace-Slug": "acme", "Authorization": f"Bearer {ctx['tok_a']}"}
    headers_c = {"X-Workspace-Slug": "acme", "Authorization": f"Bearer {ctx['tok_c']}"}
    headers_b = {"X-Workspace-Slug": "globex", "Authorization": f"Bearer {ctx['tok_b']}"}

    # Connect Carol over WS subscribed to #general + Bob in globex to verify Pub/Sub & isolation
    with (
        canvas_client.websocket_connect(f"/ws?token={ctx['tok_c']}") as ws_carol,
        canvas_client.websocket_connect(f"/ws?token={ctx['tok_b']}") as ws_bob,
    ):
        assert _recv_until(ws_carol, lambda f: f.get("type") == "ws.ready")
        assert _recv_until(ws_bob, lambda f: f.get("type") == "ws.ready")

        ws_carol.send_json({"type": "channel.subscribe", "channel_id": ch_pub})
        assert _recv_until(ws_carol, lambda f: f.get("type") == "channel.subscribed")

        # 1. GET canvas initializes starter markdown + checklist blocks at v1
        get_res = canvas_client.get(f"/api/v1/channels/{ch_pub}/canvas", headers=headers_a)
        assert get_res.status_code == 200
        c1 = get_res.json()
        assert c1["workspace_id"] == ctx["ws1_id"]
        assert c1["channel_id"] == ch_pub
        assert c1["version"] == 1
        assert [b["type"] for b in c1["blocks"]] == ["markdown", "checklist"]
        blk1_id = c1["blocks"][0]["id"]
        blk2_id = c1["blocks"][1]["id"]

        # 2. Alice acquires lock on block 1 -> Carol receives canvas.lock.acquired via Pub/Sub
        lock_res = canvas_client.post(
            f"/api/v1/channels/{ch_pub}/canvas/lock",
            headers=headers_a,
            json={"block_id": blk1_id, "ttl_seconds": 60},
        )
        assert lock_res.status_code == 200
        assert lock_res.json()["lock_owner"] == alice_id
        ev_acq = _recv_until(ws_carol, lambda f: f.get("type") == "canvas.lock.acquired")
        assert ev_acq["block_id"] == blk1_id
        assert ev_acq["lock_owner"] == alice_id

        # 3. Carol cannot acquire lock on block 1 or edit block 1 (409 LOCK_CONFLICT)
        conflict_lock = canvas_client.post(
            f"/api/v1/channels/{ch_pub}/canvas/lock",
            headers=headers_c,
            json={"block_id": blk1_id},
        )
        assert conflict_lock.status_code == 409
        assert conflict_lock.json()["code"] == "LOCK_CONFLICT"

        # 4. Carol CAN lock and edit block 2 independently!
        lock2 = canvas_client.post(
            f"/api/v1/channels/{ch_pub}/canvas/lock",
            headers=headers_c,
            json={"block_id": blk2_id},
        )
        assert lock2.status_code == 200
        assert _recv_until(ws_carol, lambda f: f.get("type") == "canvas.lock.acquired")

        save2 = canvas_client.put(
            f"/api/v1/channels/{ch_pub}/canvas",
            headers=headers_c,
            json={
                "expected_version": 1,
                "blocks": [
                    {
                        "id": b["id"],
                        "type": b["type"],
                        "content": b["content"],
                        "items": (
                            [{"id": "chk-1", "text": "Ship canvas", "checked": True}]
                            if b["id"] == blk2_id
                            else b["items"]
                        ),
                    }
                    for b in c1["blocks"]
                ],
            },
        )
        assert save2.status_code == 200
        c2 = save2.json()
        assert c2["version"] == 2
        # Block 1 lock for Alice was preserved across Carol's edit to block 2
        assert c2["blocks"][0]["lock_owner"] == alice_id
        ev_upd = _recv_until(ws_carol, lambda f: f.get("type") == "canvas.updated")
        assert ev_upd["canvas"]["version"] == 2
        assert ev_upd["updated_by"] == carol_id

        # 5. Stale optimistic concurrency write by Alice with expected_version=1 fails 409
        stale_save = canvas_client.put(
            f"/api/v1/channels/{ch_pub}/canvas",
            headers=headers_a,
            json={
                "expected_version": 1,
                "blocks": [
                    {
                        "id": blk1_id,
                        "type": "markdown",
                        "content": "Alice stale edit",
                        "items": [],
                    },
                    {
                        "id": blk2_id,
                        "type": c2["blocks"][1]["type"],
                        "content": c2["blocks"][1]["content"],
                        "items": c2["blocks"][1]["items"],
                    },
                ],
            },
        )
        assert stale_save.status_code == 409
        assert stale_save.json()["code"] == "VERSION_CONFLICT"
        assert stale_save.json()["canvas"]["version"] == 2

        # 6. Alice retries with latest expected_version=2 -> succeeds (v3) & releases lock
        ok_save = canvas_client.put(
            f"/api/v1/channels/{ch_pub}/canvas",
            headers=headers_a,
            json={
                "expected_version": 2,
                "blocks": [
                    {
                        "id": blk1_id,
                        "type": "markdown",
                        "content": "Alice merged update",
                        "items": [],
                    },
                    {
                        "id": blk2_id,
                        "type": c2["blocks"][1]["type"],
                        "content": c2["blocks"][1]["content"],
                        "items": c2["blocks"][1]["items"],
                    },
                ],
            },
        )
        assert ok_save.status_code == 200
        assert ok_save.json()["version"] == 3
        assert _recv_until(ws_carol, lambda f: f.get("type") == "canvas.updated")[
            "canvas"
        ]["version"] == 3

        unlock1 = canvas_client.delete(
            f"/api/v1/channels/{ch_pub}/canvas/lock?block_id={blk1_id}",
            headers=headers_a,
        )
        assert unlock1.status_code == 200
        ev_rel = _recv_until(ws_carol, lambda f: f.get("type") == "canvas.lock.released")
        assert ev_rel["block_id"] == blk1_id
        assert ev_rel["released_by"] == alice_id

        # 7. Cross-tenant & private channel isolation
        cross_get = canvas_client.get(f"/api/v1/channels/{ch_pub}/canvas", headers=headers_b)
        assert cross_get.status_code == 404

        priv_get = canvas_client.get(f"/api/v1/channels/{ch_priv}/canvas", headers=headers_c)
        assert priv_get.status_code == 403

        # Globex Bob received zero Acme canvas events
        ws_bob.send_json({"type": "ws.ping"})
        while True:
            frame = ws_bob.receive_json()
            assert not str(frame.get("type", "")).startswith("canvas.")
            if frame.get("type") == "ws.pong":
                break
