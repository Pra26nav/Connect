from collections.abc import AsyncIterator
from typing import Any

import fakeredis.aioredis
import httpx
import pytest
import pytest_asyncio
from beanie import init_beanie
from connect_api.db import clients
from connect_api.main import create_app
from connect_api.models import (
    ALL_DOCUMENTS,
    AnalyticsEvent,
    AuditEvent,
    Channel,
    DailyWorkspaceStats,
    Membership,
    User,
    Workspace,
)
from connect_api.security import hash_password
from mongomock_motor import AsyncMongoMockClient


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


@pytest_asyncio.fixture
async def admin_app() -> AsyncIterator[httpx.AsyncClient]:
    mongo_client = _CompatMockClient()
    redis_client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    await init_beanie(database=mongo_client["connect_test"], document_models=ALL_DOCUMENTS)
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
async def test_workspace_theming_redis_cache_and_rbac(
    admin_app: httpx.AsyncClient,
) -> None:
    ws1 = await Workspace(slug="acme", name="Acme Corp", plan="pro").insert()
    ws2 = await Workspace(slug="globex", name="Globex Corp", plan="pro").insert()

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
    bob = await User(
        email="bob@globex.test",
        username="bob",
        display_name="Bob",
        password_hash=hash_password("StrongPass123!"),
    ).insert()

    await Membership(workspace_id=str(ws1.id), user_id=str(alice.id), role="owner").insert()
    await Membership(workspace_id=str(ws1.id), user_id=str(carol.id), role="member").insert()
    await Membership(workspace_id=str(ws2.id), user_id=str(bob.id), role="owner").insert()

    token_a = (
        await admin_app.post(
            "/api/v1/auth/login",
            headers={"X-Workspace-Slug": "acme"},
            json={"email": "alice@acme.test", "password": "StrongPass123!"},
        )
    ).json()["access_token"]
    token_c = (
        await admin_app.post(
            "/api/v1/auth/login",
            headers={"X-Workspace-Slug": "acme"},
            json={"email": "carol@acme.test", "password": "StrongPass123!"},
        )
    ).json()["access_token"]
    token_b = (
        await admin_app.post(
            "/api/v1/auth/login",
            headers={"X-Workspace-Slug": "globex"},
            json={"email": "bob@globex.test", "password": "StrongPass123!"},
        )
    ).json()["access_token"]

    headers_a = {"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"}
    headers_c = {"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_c}"}
    headers_b = {"X-Workspace-Slug": "globex", "Authorization": f"Bearer {token_b}"}

    # Member cannot update workspace theme
    forbidden_patch = await admin_app.patch(
        "/api/workspace/theme",
        headers=headers_c,
        json={"accent_color": "#ff5500"},
    )
    assert forbidden_patch.status_code == 403

    # Validation rejects non-hex and javascript: logo_url
    bad_hex = await admin_app.patch(
        "/api/workspace/theme",
        headers=headers_a,
        json={"accent_color": "red"},
    )
    assert bad_hex.status_code == 422

    bad_logo = await admin_app.patch(
        "/api/workspace/theme",
        headers=headers_a,
        json={"logo_url": "javascript:alert(1)"},
    )
    assert bad_logo.status_code == 422

    # Owner updates workspace theme -> persisted in workspaces.theme, cached in Redis, audited
    patch_res = await admin_app.patch(
        "/api/workspace/theme",
        headers=headers_a,
        json={
            "accent_color": "#FF5500",
            "sidebar_color": "#112233",
            "logo_url": "https://cdn.example.com/acme.png",
        },
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["accent_color"] == "#ff5500"
    assert patch_res.json()["sidebar_color"] == "#112233"

    cached = await clients.redis_client.get(f"workspace:theme:{ws1.id}")
    assert cached is not None
    assert "#ff5500" in cached

    # Member reads cached theme
    get_c = await admin_app.get("/api/workspace/theme", headers=headers_c)
    assert get_c.status_code == 200
    assert get_c.json()["logo_url"] == "https://cdn.example.com/acme.png"

    # Workspace 2 remains completely isolated
    get_b = await admin_app.get("/api/workspace/theme", headers=headers_b)
    assert get_b.status_code == 200
    assert get_b.json()["accent_color"] is None

    audit = await AuditEvent.find(
        {"workspace_id": str(ws1.id), "action": "workspace.theme_updated"}
    ).to_list()
    assert len(audit) == 1


@pytest.mark.asyncio
async def test_admin_analytics_daily_buckets_and_timeseries(
    admin_app: httpx.AsyncClient,
) -> None:
    ws1 = await Workspace(slug="acme", name="Acme Corp", plan="pro").insert()
    ws2 = await Workspace(slug="globex", name="Globex Corp", plan="pro").insert()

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
    bob = await User(
        email="bob@globex.test",
        username="bob",
        display_name="Bob",
        password_hash=hash_password("StrongPass123!"),
    ).insert()

    await Membership(workspace_id=str(ws1.id), user_id=str(alice.id), role="owner").insert()
    await Membership(workspace_id=str(ws1.id), user_id=str(carol.id), role="member").insert()
    await Membership(workspace_id=str(ws2.id), user_id=str(bob.id), role="owner").insert()

    ch_gen = await Channel(
        workspace_id=str(ws1.id),
        name="general",
        slug="general",
        channel_type="public",
        is_private=False,
        created_by=str(alice.id),
    ).insert()
    ch_eng = await Channel(
        workspace_id=str(ws1.id),
        name="engineering",
        slug="engineering",
        channel_type="public",
        is_private=False,
        created_by=str(alice.id),
    ).insert()

    token_a = (
        await admin_app.post(
            "/api/v1/auth/login",
            headers={"X-Workspace-Slug": "acme"},
            json={"email": "alice@acme.test", "password": "StrongPass123!"},
        )
    ).json()["access_token"]
    token_c = (
        await admin_app.post(
            "/api/v1/auth/login",
            headers={"X-Workspace-Slug": "acme"},
            json={"email": "carol@acme.test", "password": "StrongPass123!"},
        )
    ).json()["access_token"]
    token_b = (
        await admin_app.post(
            "/api/v1/auth/login",
            headers={"X-Workspace-Slug": "globex"},
            json={"email": "bob@globex.test", "password": "StrongPass123!"},
        )
    ).json()["access_token"]

    headers_a = {"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"}
    headers_c = {"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_c}"}
    headers_b = {"X-Workspace-Slug": "globex", "Authorization": f"Bearer {token_b}"}

    # 2 messages in #engineering (Alice & Carol), 1 in #general (Alice), 1 reaction, 1 upload
    m1 = await admin_app.post(
        f"/api/v1/channels/{ch_eng.id}/messages",
        headers=headers_a,
        json={"text": "Eng msg 1"},
    )
    assert m1.status_code == 201
    await admin_app.post(
        f"/api/v1/channels/{ch_eng.id}/messages",
        headers=headers_c,
        json={"text": "Eng msg 2"},
    )
    await admin_app.post(
        f"/api/v1/channels/{ch_gen.id}/messages",
        headers=headers_a,
        json={"text": "General msg 1"},
    )
    await admin_app.post(
        f"/api/v1/channels/{ch_eng.id}/messages/{m1.json()['id']}/reactions",
        headers=headers_c,
        json={"emoji": "🔥"},
    )
    await admin_app.post(
        "/api/v1/uploads/presign",
        headers=headers_a,
        json={"filename": "spec.pdf", "content_type": "application/pdf", "size_bytes": 512},
    )

    # Member cannot read admin analytics
    forbidden = await admin_app.get("/api/admin/analytics", headers=headers_c)
    assert forbidden.status_code == 403

    # Owner reads admin analytics
    res = await admin_app.get("/api/admin/analytics?days=7", headers=headers_a)
    assert res.status_code == 200
    body = res.json()
    assert len(body["days"]) == 7
    assert body["totals"]["total_messages"] == 3
    assert body["totals"]["total_reactions"] == 1
    assert body["totals"]["total_uploads"] == 1
    assert body["totals"]["peak_dau"] == 2
    assert [c["channel_slug"] for c in body["busiest_channels"]] == ["engineering", "general"]
    assert [c["message_count"] for c in body["busiest_channels"]] == [2, 1]

    # Verify daily bucket and time-series documents exist for ws1 and NOT ws2
    daily_docs = await DailyWorkspaceStats.find({"workspace_id": str(ws1.id)}).to_list()
    assert len(daily_docs) == 1
    ts_events = await AnalyticsEvent.find({"workspace_id": str(ws1.id)}).to_list()
    assert len(ts_events) == 5

    ws2_analytics = await admin_app.get("/api/admin/analytics?days=7", headers=headers_b)
    assert ws2_analytics.json()["totals"]["total_messages"] == 0
