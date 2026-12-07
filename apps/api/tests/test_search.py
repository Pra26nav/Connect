from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import fakeredis.aioredis
import httpx
import pytest
import pytest_asyncio
from beanie import init_beanie
from connect_api.db import clients
from connect_api.deps import AuthContext
from connect_api.main import create_app
from connect_api.models import (
    ALL_DOCUMENTS,
    Channel,
    ChannelMember,
    Membership,
    Message,
    User,
    Workspace,
)
from connect_api.search import (
    build_meilisearch_filter,
    parse_search_query,
    search_workspace_messages,
)
from connect_api.security import ROLE_PERMISSIONS, hash_password
from connect_worker.tasks import index_message_in_search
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
async def search_app() -> AsyncIterator[httpx.AsyncClient]:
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


def test_parse_search_query_and_build_filter() -> None:
    parsed = parse_search_query("from:@Alice in:#General before:2026-12-07 deploy checklist")
    assert parsed.from_username == "alice"
    assert parsed.in_channel_slug == "general"
    assert parsed.before_dt == datetime(2026, 12, 7, tzinfo=UTC)
    assert parsed.text_query == "deploy checklist"

    with pytest.raises(ValueError, match="Invalid calendar date"):
        parse_search_query("before:2026-99-99 test")

    filter_expr = build_meilisearch_filter(
        workspace_id="ws-1",
        accessible_channel_ids=["ch-1", "ch-2"],
        author_id="u-1",
        channel_id="ch-1",
        before_dt=parsed.before_dt,
    )
    assert filter_expr.startswith('workspace_id = "ws-1" AND is_deleted = false')
    assert 'channel_id = "ch-1"' in filter_expr
    assert 'author_id = "u-1"' in filter_expr
    assert f"created_at_ts < {int(datetime(2026, 12, 7, tzinfo=UTC).timestamp())}" in filter_expr


@pytest.mark.asyncio
async def test_worker_meilisearch_sync_and_scoped_search_query(
    search_app: httpx.AsyncClient,
) -> None:
    ws1 = await Workspace(slug="acme", name="Acme", plan="pro").insert()
    ws2 = await Workspace(slug="globex", name="Globex", plan="pro").insert()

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

    ch_public = await Channel(
        workspace_id=str(ws1.id),
        name="general",
        slug="general",
        channel_type="public",
        is_private=False,
        created_by=str(alice.id),
    ).insert()
    ch_private = await Channel(
        workspace_id=str(ws1.id),
        name="leadership",
        slug="leadership",
        channel_type="private",
        is_private=True,
        created_by=str(alice.id),
    ).insert()
    ch_ws2 = await Channel(
        workspace_id=str(ws2.id),
        name="general",
        slug="general",
        channel_type="public",
        is_private=False,
        created_by=str(bob.id),
    ).insert()

    await ChannelMember(
        workspace_id=str(ws1.id), channel_id=str(ch_private.id), user_id=str(alice.id)
    ).insert()

    m1 = await Message(
        workspace_id=str(ws1.id),
        channel_id=str(ch_public.id),
        seq=1,
        author_id=str(alice.id),
        text="Release checklist ready",
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
    ).insert()
    m2 = await Message(
        workspace_id=str(ws1.id),
        channel_id=str(ch_private.id),
        seq=1,
        author_id=str(alice.id),
        text="Private leadership checklist",
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
    ).insert()
    m3 = await Message(
        workspace_id=str(ws2.id),
        channel_id=str(ch_ws2.id),
        seq=1,
        author_id=str(bob.id),
        text="Globex checklist secret",
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
    ).insert()

    # 1. Verify worker indexes into Meilisearch with workspace_id & filterableAttributes
    indexed_docs: list[dict[str, Any]] = []
    captured_search_payloads: list[dict[str, Any]] = []

    def _meili_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PATCH" and request.url.path == "/indexes/messages/settings":
            return httpx.Response(202, json={"taskUid": 1})
        if request.method == "POST" and request.url.path == "/indexes/messages/documents":
            import orjson

            docs = orjson.loads(request.content)
            indexed_docs.extend(docs)
            return httpx.Response(202, json={"taskUid": 2})
        if request.method == "POST" and request.url.path == "/indexes/messages/search":
            import orjson

            payload = orjson.loads(request.content)
            captured_search_payloads.append(payload)
            return httpx.Response(
                200,
                json={
                    "hits": [d for d in indexed_docs if d["workspace_id"] == str(ws1.id)][:1],
                    "estimatedTotalHits": 1,
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_meili_handler)) as mock_meili:
        await index_message_in_search({"http_client": mock_meili}, str(ws1.id), str(m1.id))
        await index_message_in_search({"http_client": mock_meili}, str(ws1.id), str(m2.id))
        await index_message_in_search({"http_client": mock_meili}, str(ws2.id), str(m3.id))

        assert len(indexed_docs) == 3
        assert indexed_docs[0]["workspace_id"] == str(ws1.id)
        assert indexed_docs[0]["author_username"] == "alice"
        assert indexed_docs[0]["channel_slug"] == "general"

        # Carol (not in ch_private) searches with operators via Meilisearch
        carol_auth = AuthContext(
            user_id=str(carol.id),
            workspace_id=str(ws1.id),
            role="member",
            permissions=ROLE_PERMISSIONS["member"],
        )
        res = await search_workspace_messages(
            auth=carol_auth,
            raw_query="from:@alice in:#general before:2026-12-07 checklist",
            http_client=mock_meili,
        )
        assert len(res.hits) == 1
        assert res.hits[0].id == str(m1.id)
        assert captured_search_payloads[0]["q"] == "checklist"
        assert f'workspace_id = "{ws1.id}"' in captured_search_payloads[0]["filter"]
        assert f'author_id = "{alice.id}"' in captured_search_payloads[0]["filter"]
        assert f'channel_id = "{ch_public.id}"' in captured_search_payloads[0]["filter"]

    # 2. HTTP GET /api/search isolation: Carol cannot see ch_private or ws2 messages
    token_c = (
        await search_app.post(
            "/api/v1/auth/login",
            headers={"X-Workspace-Slug": "acme"},
            json={"email": "carol@acme.test", "password": "StrongPass123!"},
        )
    ).json()["access_token"]
    headers_c = {"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_c}"}

    http_res = await search_app.get(
        "/api/search?q=from:@alice before:2026-12-07 checklist",
        headers=headers_c,
    )
    assert http_res.status_code == 200
    hit_ids = [h["id"] for h in http_res.json()["hits"]]
    assert hit_ids == [str(m1.id)]

    # Searching inaccessible private channel returns 0 hits
    priv_res = await search_app.get("/api/search?q=in:#leadership checklist", headers=headers_c)
    assert priv_res.status_code == 200
    assert priv_res.json()["hits"] == []

    # Invalid before: date returns 400
    bad_date = await search_app.get("/api/search?q=before:bad-date", headers=headers_c)
    assert bad_date.status_code == 400
