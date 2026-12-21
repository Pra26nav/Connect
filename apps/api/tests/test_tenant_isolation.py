from collections.abc import AsyncIterator

import fakeredis.aioredis
import httpx
import pytest
import pytest_asyncio
from beanie import init_beanie
from connect_api.db import clients
from connect_api.main import create_app
from connect_api.models import (
    ALL_DOCUMENTS,
    Channel,
    ChannelMember,
    Membership,
    Message,
    User,
    Workspace,
    WorkspaceInvite,
)
from connect_api.security import decode_access_token, hash_password
from mongomock_motor import AsyncMongoMockClient


@pytest_asyncio.fixture
async def isolated_app() -> AsyncIterator[httpx.AsyncClient]:
    mongo_client = AsyncMongoMockClient()
    redis_client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    db = mongo_client["connect_test"]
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
            # mongomock ignores partialFilterExpression; drop partial unique indexes in mock DB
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

    await init_beanie(
        database=db,
        document_models=ALL_DOCUMENTS,
    )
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


async def _seed_workspaces_and_users() -> dict[str, object]:
    ws1 = await Workspace(slug="acme", name="Acme Corp", plan="pro").insert()
    ws2 = await Workspace(slug="globex", name="Globex Corp", plan="enterprise").insert()

    user_a = await User(
        email="alice@acme.test",
        username="alice",
        display_name="Alice Acme",
        password_hash=hash_password("StrongPass123!"),
    ).insert()
    user_b = await User(
        email="bob@globex.test",
        username="bob",
        display_name="Bob Globex",
        password_hash=hash_password("StrongPass123!"),
    ).insert()
    user_c = await User(
        email="carol@acme.test",
        username="carol",
        display_name="Carol Member",
        password_hash=hash_password("StrongPass123!"),
    ).insert()

    await Membership(
        workspace_id=str(ws1.id), user_id=str(user_a.id), role="owner"
    ).insert()
    await Membership(
        workspace_id=str(ws1.id), user_id=str(user_c.id), role="member"
    ).insert()
    await Membership(
        workspace_id=str(ws2.id), user_id=str(user_b.id), role="owner"
    ).insert()

    return {
        "ws1": ws1,
        "ws2": ws2,
        "user_a": user_a,
        "user_b": user_b,
        "user_c": user_c,
    }


def test_all_tenant_compound_indexes_start_with_workspace_id() -> None:
    tenant_models = [Membership, Channel, ChannelMember, Message, WorkspaceInvite]
    for model in tenant_models:
        indexes = getattr(model.Settings, "indexes", [])
        assert indexes, f"{model.__name__} should define compound indexes"
        for idx in indexes:
            first_key = next(iter(idx.document["key"].keys()))
            assert first_key == "workspace_id", (
                f"{model.__name__} index {idx.document} does not start with workspace_id"
            )


@pytest.mark.asyncio
async def test_tenant_resolution_subdomain_header_and_redis_cache(
    isolated_app: httpx.AsyncClient,
) -> None:
    seeded = await _seed_workspaces_and_users()
    ws1: Workspace = seeded["ws1"]  # type: ignore[assignment]

    # 1. Resolve via X-Workspace-Slug header and populate 60s Redis cache
    login_res = await isolated_app.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "alice@acme.test", "password": "StrongPass123!"},
    )
    assert login_res.status_code == 200
    cached_id = await clients.redis_client.get("tenant:slug:acme")
    assert cached_id == str(ws1.id)
    ttl = await clients.redis_client.ttl("tenant:slug:acme")
    assert 0 < ttl <= 60

    token = login_res.json()["access_token"]
    claims = decode_access_token(token)
    assert claims.workspace_id == str(ws1.id)
    assert claims.role == "owner"

    # 2. Resolve via {slug}.localhost subdomain
    me_subdomain = await isolated_app.get(
        "/api/v1/auth/me",
        headers={"Host": "acme.localhost:8000", "Authorization": f"Bearer {token}"},
    )
    assert me_subdomain.status_code == 200
    assert me_subdomain.json()["membership"]["workspace_id"] == str(ws1.id)

    # 3. Unknown workspace returns 404
    unknown_res = await isolated_app.get(
        "/api/v1/channels",
        headers={"X-Workspace-Slug": "does-not-exist"},
    )
    assert unknown_res.status_code == 404


@pytest.mark.asyncio
async def test_user_a_in_workspace1_cannot_read_list_or_mutate_workspace2(
    isolated_app: httpx.AsyncClient,
) -> None:
    await _seed_workspaces_and_users()

    # Login User A (Workspace 1: acme) and User B (Workspace 2: globex)
    res_a = await isolated_app.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "alice@acme.test", "password": "StrongPass123!"},
    )
    assert res_a.status_code == 200
    token_a = res_a.json()["access_token"]

    res_b = await isolated_app.post(
        "/api/v1/auth/login",
        headers={"Host": "globex.yourapp.com"},
        json={"email": "bob@globex.test", "password": "StrongPass123!"},
    )
    assert res_b.status_code == 200
    token_b = res_b.json()["access_token"]

    # Create a channel and message in Workspace 1
    ch1_res = await isolated_app.post(
        "/api/v1/channels",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"},
        json={"name": "acme-general", "channel_type": "public"},
    )
    assert ch1_res.status_code == 201
    ch1_id = ch1_res.json()["id"]

    # Create a channel and secret message in Workspace 2
    ch2_res = await isolated_app.post(
        "/api/v1/channels",
        headers={"X-Workspace-Slug": "globex", "Authorization": f"Bearer {token_b}"},
        json={"name": "globex-secret", "channel_type": "public"},
    )
    assert ch2_res.status_code == 201
    ch2_id = ch2_res.json()["id"]

    msg2_res = await isolated_app.post(
        f"/api/v1/channels/{ch2_id}/messages",
        headers={"X-Workspace-Slug": "globex", "Authorization": f"Bearer {token_b}"},
        json={"text": "Top secret Globex roadmap"},
    )
    assert msg2_res.status_code == 201
    msg2_id = msg2_res.json()["id"]

    # 1. User A cannot list Workspace 2 channels when using acme context
    list_a = await isolated_app.get(
        "/api/v1/channels",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"},
    )
    assert list_a.status_code == 200
    assert [c["id"] for c in list_a.json()] == [ch1_id]

    # 2. User A cannot replay Workspace 1 JWT against Workspace 2 slug/subdomain
    cross_host_res = await isolated_app.get(
        "/api/v1/channels",
        headers={"X-Workspace-Slug": "globex", "Authorization": f"Bearer {token_a}"},
    )
    assert cross_host_res.status_code == 403

    cross_sub_res = await isolated_app.get(
        f"/api/v1/channels/{ch2_id}/messages",
        headers={"Host": "globex.localhost", "Authorization": f"Bearer {token_a}"},
    )
    assert cross_sub_res.status_code == 403

    # 3. User A cannot read Workspace 2 channel messages even with acme context
    read_cross = await isolated_app.get(
        f"/api/v1/channels/{ch2_id}/messages",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"},
    )
    assert read_cross.status_code == 404

    # 4. User A cannot join Workspace 2 channel
    join_cross = await isolated_app.post(
        f"/api/v1/channels/{ch2_id}/join",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"},
    )
    assert join_cross.status_code == 404

    # 5. User A cannot post, edit, or delete messages in Workspace 2
    post_cross = await isolated_app.post(
        f"/api/v1/channels/{ch2_id}/messages",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"},
        json={"text": "Injected cross-tenant message"},
    )
    assert post_cross.status_code == 404

    patch_cross = await isolated_app.patch(
        f"/api/v1/channels/{ch2_id}/messages/{msg2_id}",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"},
        json={"text": "Tampered"},
    )
    assert patch_cross.status_code == 404

    delete_cross = await isolated_app.delete(
        f"/api/v1/channels/{ch2_id}/messages/{msg2_id}",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"},
    )
    assert delete_cross.status_code == 404

    # Verify Workspace 2 message remains completely intact
    verify_b = await isolated_app.get(
        f"/api/v1/channels/{ch2_id}/messages",
        headers={"X-Workspace-Slug": "globex", "Authorization": f"Bearer {token_b}"},
    )
    assert verify_b.status_code == 200
    items = verify_b.json()["items"]
    assert len(items) == 1
    assert items[0]["text"] == "Top secret Globex roadmap"


@pytest.mark.asyncio
async def test_auth_refresh_invites_rbac_unreads_and_cursor_pagination(
    isolated_app: httpx.AsyncClient,
) -> None:
    await _seed_workspaces_and_users()

    # Login Alice (owner in acme) -> check httpOnly refresh cookie & token rotation
    login_a = await isolated_app.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "alice@acme.test", "password": "StrongPass123!"},
    )
    assert login_a.status_code == 200
    assert "refresh_token" in login_a.cookies
    token_a = login_a.json()["access_token"]

    refresh_res = await isolated_app.post(
        "/api/v1/auth/refresh",
        headers={"X-Workspace-Slug": "acme"},
    )
    assert refresh_res.status_code == 200
    token_a_refreshed = refresh_res.json()["access_token"]
    assert token_a_refreshed

    # Create a guest invite as owner
    invite_res = await isolated_app.post(
        "/api/v1/invites",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"},
        json={"role": "guest", "max_uses": 1},
    )
    assert invite_res.status_code == 201
    invite_code = invite_res.json()["code"]

    # Register a new guest user via invite_code
    reg_guest = await isolated_app.post(
        "/api/v1/auth/register",
        headers={"X-Workspace-Slug": "acme"},
        json={
            "email": "guest@external.test",
            "username": "extguest",
            "display_name": "External Guest",
            "password": "GuestPassword123!",
            "invite_code": invite_code,
        },
    )
    assert reg_guest.status_code == 201

    login_guest = await isolated_app.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "guest@external.test", "password": "GuestPassword123!"},
    )
    assert login_guest.status_code == 200
    guest_token = login_guest.json()["access_token"]
    assert login_guest.json()["membership"]["role"] == "guest"

    # RBAC check: guest CANNOT create channels or invites (403)
    guest_create_ch = await isolated_app.post(
        "/api/v1/channels",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {guest_token}"},
        json={"name": "forbidden-channel", "channel_type": "public"},
    )
    assert guest_create_ch.status_code == 403

    # Owner creates a channel and posts 5 messages
    ch_res = await isolated_app.post(
        "/api/v1/channels",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"},
        json={"name": "engineering", "channel_type": "public"},
    )
    assert ch_res.status_code == 201
    ch_id = ch_res.json()["id"]

    for idx in range(1, 6):
        msg_res = await isolated_app.post(
            f"/api/v1/channels/{ch_id}/messages",
            headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"},
            json={"text": f"Message #{idx}"},
        )
        assert msg_res.status_code == 201
        assert msg_res.json()["seq"] == idx

    # Carol (member) joins channel and checks O(1) unread count (5 - 0 = 5)
    login_carol = await isolated_app.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "carol@acme.test", "password": "StrongPass123!"},
    )
    carol_token = login_carol.json()["access_token"]

    join_res = await isolated_app.post(
        f"/api/v1/channels/{ch_id}/join",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {carol_token}"},
    )
    assert join_res.status_code == 200

    ch_list_before = await isolated_app.get(
        "/api/v1/channels",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {carol_token}"},
    )
    assert ch_list_before.status_code == 200
    assert ch_list_before.json()[0]["unread_count"] == 5

    # Mark read up to seq=3 -> unread_count becomes 5 - 3 = 2
    read_res = await isolated_app.post(
        f"/api/v1/channels/{ch_id}/read",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {carol_token}"},
        json={"last_read_seq": 3},
    )
    assert read_res.status_code == 200

    ch_list_after = await isolated_app.get(
        "/api/v1/channels",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {carol_token}"},
    )
    assert ch_list_after.json()[0]["unread_count"] == 2

    # Cursor pagination with before_id (page size 2 across 5 messages)
    page1 = await isolated_app.get(
        f"/api/v1/channels/{ch_id}/messages?limit=2",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {carol_token}"},
    )
    assert page1.status_code == 200
    p1 = page1.json()
    assert [m["seq"] for m in p1["items"]] == [5, 4]
    assert p1["has_more"] is True
    assert p1["next_cursor"] == p1["items"][-1]["id"]

    page2 = await isolated_app.get(
        f"/api/v1/channels/{ch_id}/messages?limit=2&before_id={p1['next_cursor']}",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {carol_token}"},
    )
    assert page2.status_code == 200
    p2 = page2.json()
    assert [m["seq"] for m in p2["items"]] == [3, 2]
    assert p2["has_more"] is True

    page3 = await isolated_app.get(
        f"/api/v1/channels/{ch_id}/messages?limit=2&before_id={p2['next_cursor']}",
        headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {carol_token}"},
    )
    assert page3.status_code == 200
    p3 = page3.json()
    assert [m["seq"] for m in p3["items"]] == [1]
    assert p3["has_more"] is False
    assert p3["next_cursor"] is None


@pytest.mark.asyncio
async def test_demo_login_and_tier1_api_endpoints_isolation(
    isolated_app: httpx.AsyncClient,
) -> None:
    seeded = await _seed_workspaces_and_users()
    ws1: Workspace = seeded["ws1"]  # type: ignore[assignment]

    demo_a = await isolated_app.post(
        "/api/auth/demo-login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "alice@acme.test", "workspace_slug": "acme"},
    )
    assert demo_a.status_code == 200
    assert "refresh_token" in demo_a.cookies
    token_a = demo_a.json()["access_token"]
    assert decode_access_token(token_a).workspace_id == str(ws1.id)

    ws_list = await isolated_app.get("/api/workspaces")
    assert ws_list.status_code == 200
    assert {w["slug"] for w in ws_list.json()} == {"acme", "globex"}

    demo_b = await isolated_app.post(
        "/api/auth/demo-login",
        json={"email": "bob@globex.test", "workspace_slug": "globex"},
    )
    assert demo_b.status_code == 200
    token_b = demo_b.json()["access_token"]

    ch_b = await isolated_app.post(
        "/api/v1/channels",
        headers={"X-Workspace-Slug": "globex", "Authorization": f"Bearer {token_b}"},
        json={"name": "globex-only", "channel_type": "public"},
    )
    assert ch_b.status_code == 201
    ch_b_id = ch_b.json()["id"]

    # Acme cannot list, read, write, or mark-read on Globex channel via /api/* endpoints
    assert (
        await isolated_app.get(
            "/api/channels",
            headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"},
        )
    ).json() == []
    assert (
        await isolated_app.get(
            f"/api/channels/{ch_b_id}/messages",
            headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"},
        )
    ).status_code == 404
    assert (
        await isolated_app.post(
            f"/api/channels/{ch_b_id}/messages",
            headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"},
            json={"text": "cross-tenant blocked", "client_msg_id": "cross-1"},
        )
    ).status_code == 404
    assert (
        await isolated_app.post(
            f"/api/channels/{ch_b_id}/read",
            headers={"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"},
            json={"last_read_seq": 1},
        )
    ).status_code == 404
