from collections.abc import AsyncIterator

import fakeredis.aioredis
import httpx
import pytest
import pytest_asyncio
from beanie import init_beanie
from connect_api.config import get_settings
from connect_api.db import clients
from connect_api.main import create_app
from connect_api.models import ALL_DOCUMENTS, Channel, ChannelMember, Membership, User, Workspace
from connect_api.security import decode_access_token, hash_password
from mongomock_motor import AsyncMongoMockClient


@pytest_asyncio.fixture
async def demo_client() -> AsyncIterator[httpx.AsyncClient]:
    mongo_client = AsyncMongoMockClient()
    redis_client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    db = mongo_client["connect_demo_test"]
    orig_list_names = db.list_collection_names
    orig_get_collection = db.get_collection
    orig_create_collection = db.create_collection

    async def _compat_list_collection_names(*args: object, **kwargs: object) -> list[str]:
        kwargs.pop("authorizedCollections", None)
        kwargs.pop("nameOnly", None)
        return await orig_list_names(*args, **kwargs)

    async def _compat_create_collection(
        name: str, *args: object, **kwargs: object
    ) -> object:
        kwargs.pop("timeseries", None)
        kwargs.pop("expireAfterSeconds", None)
        await orig_create_collection(name, *args, **kwargs)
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

    db.list_collection_names = _compat_list_collection_names  # type: ignore[method-assign]
    db.create_collection = _compat_create_collection  # type: ignore[method-assign]
    db.get_collection = _compat_get_collection  # type: ignore[method-assign]

    await init_beanie(database=db, document_models=ALL_DOCUMENTS)
    clients.mongo_client = mongo_client
    clients.redis_client = redis_client
    clients.arq_pool = None

    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client

    await redis_client.aclose()
    clients.mongo_client = None
    clients.redis_client = None


@pytest.mark.asyncio
async def test_demo_login_and_api_aliases_with_isolation(
    demo_client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_acme = await Workspace(slug="acme", name="Acme Corp", plan="pro").insert()
    ws_globex = await Workspace(slug="globex", name="Globex Corp", plan="enterprise").insert()

    alice = await User(
        email="alice@connect.local",
        username="alice",
        display_name="Alice Mercer",
        password_hash=hash_password("password123!"),
    ).insert()
    bob = await User(
        email="bob@connect.local",
        username="bob",
        display_name="Bob Vance",
        password_hash=hash_password("password123!"),
    ).insert()

    await Membership(workspace_id=str(ws_acme.id), user_id=str(alice.id), role="owner").insert()
    await Membership(workspace_id=str(ws_globex.id), user_id=str(bob.id), role="owner").insert()

    ch_acme = await Channel(
        workspace_id=str(ws_acme.id),
        name="general",
        slug="general",
        channel_type="public",
        is_private=False,
        created_by=str(alice.id),
    ).insert()
    await ChannelMember(
        workspace_id=str(ws_acme.id), channel_id=str(ch_acme.id), user_id=str(alice.id)
    ).insert()

    ch_globex = await Channel(
        workspace_id=str(ws_globex.id),
        name="globex-hq",
        slug="globex-hq",
        channel_type="public",
        is_private=False,
        created_by=str(bob.id),
    ).insert()
    await ChannelMember(
        workspace_id=str(ws_globex.id), channel_id=str(ch_globex.id), user_id=str(bob.id)
    ).insert()

    # 1. One-click demo login sets httpOnly refresh_token cookie + workspace-scoped JWT
    demo_res = await demo_client.post(
        "/api/auth/demo-login",
        headers={"X-Workspace-Slug": "acme"},
        json={"workspace_slug": "acme", "role": "owner"},
    )
    assert demo_res.status_code == 200
    body = demo_res.json()
    assert "refresh_token" in demo_res.cookies
    claims = decode_access_token(body["access_token"])
    assert claims.workspace_id == str(ws_acme.id)
    assert claims.role == "owner"

    # Mismatch between header and body slug is rejected
    mismatch_res = await demo_client.post(
        "/api/auth/demo-login",
        headers={"X-Workspace-Slug": "acme"},
        json={"workspace_slug": "globex", "role": "owner"},
    )
    assert mismatch_res.status_code == 403

    # Disabled in production
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "production")
    prod_res = await demo_client.post(
        "/api/auth/demo-login",
        json={"workspace_slug": "acme", "role": "owner"},
    )
    assert prod_res.status_code == 403
    monkeypatch.setattr(settings, "app_env", "development")

    # 2. /api/workspaces, /api/channels, /api/channels/{id}/messages, /api/channels/{id}/read
    acme_headers = {
        "X-Workspace-Slug": "acme",
        "Authorization": f"Bearer {body['access_token']}",
    }
    ws_list = await demo_client.get("/api/workspaces")
    assert ws_list.status_code == 200
    assert {w["slug"] for w in ws_list.json()} == {"acme", "globex"}

    ch_list = await demo_client.get("/api/channels", headers=acme_headers)
    assert ch_list.status_code == 200
    assert [c["slug"] for c in ch_list.json()] == ["general"]

    msg1 = await demo_client.post(
        f"/api/channels/{ch_acme.id}/messages",
        headers=acme_headers,
        json={"text": "First message", "client_msg_id": "idem-1"},
    )
    assert msg1.status_code == 201
    assert msg1.json()["seq"] == 1

    # Idempotency check
    msg1_dup = await demo_client.post(
        f"/api/channels/{ch_acme.id}/messages",
        headers=acme_headers,
        json={"text": "First message", "client_msg_id": "idem-1"},
    )
    assert msg1_dup.status_code == 201
    assert msg1_dup.json()["id"] == msg1.json()["id"]

    msg2 = await demo_client.post(
        f"/api/channels/{ch_acme.id}/messages",
        headers=acme_headers,
        json={"text": "Second message", "client_msg_id": "idem-2"},
    )
    assert msg2.status_code == 201
    assert msg2.json()["seq"] == 2

    page1 = await demo_client.get(
        f"/api/channels/{ch_acme.id}/messages?limit=1",
        headers=acme_headers,
    )
    assert page1.status_code == 200
    assert len(page1.json()["items"]) == 1
    assert page1.json()["has_more"] is True

    page2 = await demo_client.get(
        f"/api/channels/{ch_acme.id}/messages?limit=1&before_id={page1.json()['next_cursor']}",
        headers=acme_headers,
    )
    assert page2.status_code == 200
    assert len(page2.json()["items"]) == 1
    assert page2.json()["items"][0]["text"] == "First message"

    read_res = await demo_client.post(
        f"/api/channels/{ch_acme.id}/read",
        headers=acme_headers,
        json={"last_read_seq": 2},
    )
    assert read_res.status_code == 200
    assert read_res.json()["last_read_seq"] == 2

    # Cross-tenant guard on /api/channels/{globex_id}/messages
    cross_res = await demo_client.get(
        f"/api/channels/{ch_globex.id}/messages",
        headers=acme_headers,
    )
    assert cross_res.status_code == 404
