from collections.abc import Iterator
from typing import Any

import fakeredis
import fakeredis.aioredis
import pytest
from connect_api import config as config_module
from connect_api import db as db_module
from connect_api.main import create_app
from connect_api.models import Channel, ChannelMember, Membership, User, Workspace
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


def _recv_non_presence(ws: Any) -> dict[str, Any]:
    while True:
        frame = ws.receive_json()
        if frame.get("type") != "presence.update":
            return frame


@pytest.fixture
def huddle_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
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

    config_module.get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as client:
        yield client
    config_module.get_settings.cache_clear()


def _seed_huddle_fixtures(client: TestClient) -> dict[str, Any]:
    async def _seed() -> dict[str, Any]:
        ws1 = await Workspace(slug="acme", name="Acme Corp", plan="pro").insert()
        ws2 = await Workspace(slug="globex", name="Globex Corp", plan="enterprise").insert()

        users = []
        for idx in range(1, 6):
            u = await User(
                email=f"u{idx}@acme.test",
                username=f"user{idx}",
                display_name=f"User {idx}",
                password_hash=hash_password("StrongPass123!"),
            ).insert()
            users.append(u)
            role = "owner" if idx == 1 else "member"
            await Membership(workspace_id=str(ws1.id), user_id=str(u.id), role=role).insert()

        bob_g = await User(
            email="bob@globex.test",
            username="bobg",
            display_name="Bob Globex",
            password_hash=hash_password("StrongPass123!"),
        ).insert()
        await Membership(workspace_id=str(ws2.id), user_id=str(bob_g.id), role="owner").insert()

        pub_ch = await Channel(
            workspace_id=str(ws1.id),
            name="general",
            slug="general",
            channel_type="public",
            is_private=False,
            created_by=str(users[0].id),
        ).insert()
        priv_ch = await Channel(
            workspace_id=str(ws1.id),
            name="secret-room",
            slug="secret-room",
            channel_type="private",
            is_private=True,
            created_by=str(users[0].id),
        ).insert()
        await ChannelMember(
            workspace_id=str(ws1.id),
            channel_id=str(priv_ch.id),
            user_id=str(users[0].id),
        ).insert()

        ws2_ch = await Channel(
            workspace_id=str(ws2.id),
            name="globex-general",
            slug="globex-general",
            channel_type="public",
            is_private=False,
            created_by=str(bob_g.id),
        ).insert()

        return {
            "ws1_id": str(ws1.id),
            "ws2_id": str(ws2.id),
            "pub_ch_id": str(pub_ch.id),
            "priv_ch_id": str(priv_ch.id),
            "ws2_ch_id": str(ws2_ch.id),
            "user_ids": [str(u.id) for u in users],
            "bob_g_id": str(bob_g.id),
        }

    assert client.portal is not None
    ids = client.portal.call(_seed)

    tokens = []
    for idx in range(1, 6):
        tok = client.post(
            "/api/v1/auth/login",
            headers={"X-Workspace-Slug": "acme"},
            json={"email": f"u{idx}@acme.test", "password": "StrongPass123!"},
        ).json()["access_token"]
        tokens.append(tok)

    token_g = client.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "globex"},
        json={"email": "bob@globex.test", "password": "StrongPass123!"},
    ).json()["access_token"]

    return {**ids, "tokens": tokens, "token_g": token_g}


def test_huddle_ice_config_from_env(
    huddle_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _seed_huddle_fixtures(huddle_client)

    monkeypatch.setenv("STUN_URLS", "stun:stun1.example.com:3478")
    monkeypatch.setenv("TURN_URLS", "turn:turn.example.com:3478?transport=udp")
    monkeypatch.setenv("TURN_SHARED_SECRET", "super-secret-turn-hmac")
    monkeypatch.setenv("HUDDLE_MAX_PARTICIPANTS", "4")
    config_module.get_settings.cache_clear()

    res = huddle_client.get(
        "/api/v1/huddle/config",
        headers={
            "X-Workspace-Slug": "acme",
            "Authorization": f"Bearer {ctx['tokens'][0]}",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["max_participants"] == 4
    assert body["ice_servers"][0] == {
        "urls": "stun:stun1.example.com:3478",
        "username": None,
        "credential": None,
    }
    assert body["ice_servers"][1]["urls"] == "turn:turn.example.com:3478?transport=udp"
    assert body["ice_servers"][1]["username"].endswith(f":{ctx['user_ids'][0]}")
    assert body["ice_servers"][1]["credential"]

    # Cross-workspace token must be rejected
    bad_res = huddle_client.get(
        "/api/v1/huddle/config",
        headers={
            "X-Workspace-Slug": "globex",
            "Authorization": f"Bearer {ctx['tokens'][0]}",
        },
    )
    assert bad_res.status_code == 403


def test_huddle_capacity_limit_targeted_signaling_and_disconnect_cleanup(
    huddle_client: TestClient,
) -> None:
    ctx = _seed_huddle_fixtures(huddle_client)
    pub_ch = ctx["pub_ch_id"]
    u1, u2, u3, u4, _u5 = ctx["user_ids"]

    with (
        huddle_client.websocket_connect(f"/ws?token={ctx['tokens'][0]}") as ws1,
        huddle_client.websocket_connect(f"/ws?token={ctx['tokens'][1]}") as ws2,
        huddle_client.websocket_connect(f"/ws?token={ctx['tokens'][2]}") as ws3,
        huddle_client.websocket_connect(f"/ws?token={ctx['tokens'][3]}") as ws4,
        huddle_client.websocket_connect(f"/ws?token={ctx['tokens'][4]}") as ws5,
    ):
        for sock in (ws1, ws2, ws3, ws4, ws5):
            assert _recv_until(sock, lambda f: f.get("type") == "ws.ready")["type"] == "ws.ready"

        # 4 participants join successfully
        for idx, (sock, uid) in enumerate([(ws1, u1), (ws2, u2), (ws3, u3), (ws4, u4)], start=1):
            sock.send_json({"type": "huddle.join", "channel_id": pub_ch, "muted": False})
            state_frame = _recv_until(
                sock,
                lambda f, expected_len=idx: (
                    f.get("type") == "huddle.state"
                    and len(f.get("participants", [])) == expected_len
                ),
            )
            assert state_frame["max_participants"] == 4
            assert state_frame["participants"][-1]["user_id"] == uid

        # 5th participant is rejected with HUDDLE_FULL
        ws5.send_json({"type": "huddle.join", "channel_id": pub_ch})
        err_full = _recv_non_presence(ws5)
        assert err_full["type"] == "ws.error"
        assert err_full["code"] == "HUDDLE_FULL"

        # u1 updates mute & speaking via huddle.state
        ws1.send_json(
            {"type": "huddle.state", "channel_id": pub_ch, "muted": False, "speaking": True}
        )
        speaking_state = _recv_until(
            ws2,
            lambda f: (
                f.get("type") == "huddle.state"
                and any(p["user_id"] == u1 and p["speaking"] is True for p in f["participants"])
            ),
        )
        assert len(speaking_state["participants"]) == 4

        # Targeted signaling u1 -> u2 (offer), u2 -> u1 (answer), u1 -> u2 (ice)
        # Verify u3 receives NONE of the targeted WebRTC frames
        ws1.send_json(
            {
                "type": "huddle.offer",
                "channel_id": pub_ch,
                "target_user_id": u2,
                "sdp": {"type": "offer", "sdp": "v=0-offer-u1-u2"},
            }
        )
        offer = _recv_until(ws2, lambda f: f.get("type") == "huddle.offer")
        assert offer["from_user_id"] == u1
        assert offer["sdp"]["sdp"] == "v=0-offer-u1-u2"

        ws2.send_json(
            {
                "type": "huddle.answer",
                "channel_id": pub_ch,
                "target_user_id": u1,
                "sdp": {"type": "answer", "sdp": "v=0-answer-u2-u1"},
            }
        )
        answer = _recv_until(ws1, lambda f: f.get("type") == "huddle.answer")
        assert answer["from_user_id"] == u2

        ws1.send_json(
            {
                "type": "huddle.ice",
                "channel_id": pub_ch,
                "target_user_id": u2,
                "candidate": {"candidate": "candidate:1 1 UDP 2122252543 127.0.0.1 50000 typ host"},
            }
        )
        ice = _recv_until(ws2, lambda f: f.get("type") == "huddle.ice")
        assert ice["from_user_id"] == u1

        # Ping barrier on ws3 ensures targeted offer/answer/ice never leaked to u3
        ws3.send_json({"type": "ws.ping"})
        while True:
            frame = _recv_non_presence(ws3)
            assert frame["type"] not in {"huddle.offer", "huddle.answer", "huddle.ice"}
            if frame["type"] == "ws.pong":
                break

        # u4 leaves explicitly -> frees slot for u5
        ws4.send_json({"type": "huddle.leave", "channel_id": pub_ch})
        _recv_until(
            ws1,
            lambda f: f.get("type") == "huddle.state" and len(f.get("participants", [])) == 3,
        )

        ws5.send_json({"type": "huddle.join", "channel_id": pub_ch, "muted": True})
        joined_u5 = _recv_until(
            ws5,
            lambda f: f.get("type") == "huddle.state" and len(f.get("participants", [])) == 4,
        )
        u5_id = ctx["user_ids"][4]
        assert any(
            p["user_id"] == u5_id and p["muted"] for p in joined_u5["participants"]
        )


def test_huddle_strict_workspace_and_channel_membership_isolation(
    huddle_client: TestClient,
) -> None:
    ctx = _seed_huddle_fixtures(huddle_client)
    pub_ch = ctx["pub_ch_id"]
    priv_ch = ctx["priv_ch_id"]
    ws2_ch = ctx["ws2_ch_id"]
    u1 = ctx["user_ids"][0]
    bob_g = ctx["bob_g_id"]

    with (
        huddle_client.websocket_connect(f"/ws?token={ctx['tokens'][0]}") as ws1,
        huddle_client.websocket_connect(f"/ws?token={ctx['tokens'][1]}") as ws2,
        huddle_client.websocket_connect(f"/ws?token={ctx['token_g']}") as ws_g,
    ):
        for sock in (ws1, ws2, ws_g):
            assert _recv_until(sock, lambda f: f.get("type") == "ws.ready")["type"] == "ws.ready"

        # u1 joins acme public channel huddle; bob_g joins globex public channel huddle
        ws1.send_json({"type": "huddle.join", "channel_id": pub_ch})
        _recv_until(ws1, lambda f: f.get("type") == "huddle.state")

        ws_g.send_json({"type": "huddle.join", "channel_id": ws2_ch})
        _recv_until(ws_g, lambda f: f.get("type") == "huddle.state")

        # 1. Cross-workspace user (bob_g in globex) cannot join acme's channel huddle
        ws_g.send_json({"type": "huddle.join", "channel_id": pub_ch})
        err_cross = _recv_non_presence(ws_g)
        assert err_cross["type"] == "ws.error"
        assert err_cross["code"] == "CHANNEL_NOT_FOUND"

        # 2. Cross-workspace relay attempt is blocked
        ws1.send_json(
            {
                "type": "huddle.offer",
                "channel_id": pub_ch,
                "target_user_id": bob_g,
                "sdp": {"type": "offer", "sdp": "v=0-cross-tenant"},
            }
        )
        err_target = _recv_non_presence(ws1)
        assert err_target["type"] == "ws.error"
        assert err_target["code"] == "HUDDLE_TARGET_FORBIDDEN"

        # 3. Private channel non-member (u2 not in secret-room) cannot join or signal in secret-room
        ws1.send_json({"type": "huddle.join", "channel_id": priv_ch})
        _recv_until(
            ws1,
            lambda f: f.get("type") == "huddle.state" and f.get("channel_id") == priv_ch,
        )

        ws2.send_json({"type": "huddle.join", "channel_id": priv_ch})
        err_priv = _recv_non_presence(ws2)
        assert err_priv["type"] == "ws.error"
        assert err_priv["code"] == "CHANNEL_FORBIDDEN"

        ws2.send_json(
            {
                "type": "huddle.offer",
                "channel_id": priv_ch,
                "target_user_id": u1,
                "sdp": {"type": "offer", "sdp": "v=0-intruder"},
            }
        )
        err_priv_sig = _recv_non_presence(ws2)
        assert err_priv_sig["type"] == "ws.error"
        assert err_priv_sig["code"] == "CHANNEL_FORBIDDEN"

        # 4. Same-channel non-huddle member cannot target u1 until they join the huddle
        ws2.send_json(
            {
                "type": "huddle.ice",
                "channel_id": pub_ch,
                "target_user_id": u1,
                "candidate": {"candidate": "candidate:spoof"},
            }
        )
        err_not_joined = _recv_non_presence(ws2)
        assert err_not_joined["type"] == "ws.error"
        assert err_not_joined["code"] == "HUDDLE_NOT_JOINED"

        # Ensure neither u2 nor bob_g received u1's secret-room state
        ws2.send_json({"type": "ws.ping"})
        assert _recv_non_presence(ws2)["type"] == "ws.pong"

        ws_g.send_json({"type": "ws.ping"})
        assert _recv_non_presence(ws_g)["type"] == "ws.pong"
