from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import fakeredis.aioredis
import httpx
import orjson
import pytest
import pytest_asyncio
from beanie import init_beanie
from connect_api.ai import catchup_cache_key, faiss_store
from connect_api.config import get_settings
from connect_api.db import clients
from connect_api.main import create_app
from connect_api.models import (
    ALL_DOCUMENTS,
    Channel,
    ChannelMember,
    Membership,
    Message,
    MessageChunk,
    User,
    Workspace,
)
from connect_api.security import hash_password
from connect_worker.tasks import index_message_chunk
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


def _parse_sse(raw_body: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw_body.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.split("\n"):
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((event_name, orjson.loads("\n".join(data_lines))))
    return events


@pytest_asyncio.fixture
async def ai_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setenv("FAISS_INDEX_DIR", str(tmp_path / "faiss"))
    get_settings.cache_clear()
    faiss_store.clear()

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

    faiss_store.clear()
    get_settings.cache_clear()
    await redis_client.aclose()
    clients.mongo_client = None
    clients.redis_client = None


@pytest.mark.asyncio
async def test_worker_chunk_indexing_catch_me_up_sse_and_rag_isolation(
    ai_app: httpx.AsyncClient,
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
        last_seq=3,
        created_by=str(alice.id),
    ).insert()
    ch_private = await Channel(
        workspace_id=str(ws1.id),
        name="leadership",
        slug="leadership",
        channel_type="private",
        is_private=True,
        last_seq=1,
        created_by=str(alice.id),
    ).insert()
    ch_ws2 = await Channel(
        workspace_id=str(ws2.id),
        name="general",
        slug="general",
        channel_type="public",
        is_private=False,
        last_seq=1,
        created_by=str(bob.id),
    ).insert()

    # Carol read up to seq=1 in #general (so seq 2 & 3 are unread) and is NOT in #leadership
    await ChannelMember(
        workspace_id=str(ws1.id),
        channel_id=str(ch_public.id),
        user_id=str(carol.id),
        last_read_seq=1,
    ).insert()
    await ChannelMember(
        workspace_id=str(ws1.id),
        channel_id=str(ch_private.id),
        user_id=str(alice.id),
        last_read_seq=1,
    ).insert()

    m1 = await Message(
        workspace_id=str(ws1.id),
        channel_id=str(ch_public.id),
        seq=1,
        author_id=str(alice.id),
        text="Old read message about coffee",
    ).insert()
    m2 = await Message(
        workspace_id=str(ws1.id),
        channel_id=str(ch_public.id),
        seq=2,
        author_id=str(alice.id),
        text="Kubernetes deploy scheduled for Friday",
    ).insert()
    m3 = await Message(
        workspace_id=str(ws1.id),
        channel_id=str(ch_public.id),
        seq=3,
        author_id=str(carol.id),
        text="Database backup verified before Friday deploy",
    ).insert()
    m_priv = await Message(
        workspace_id=str(ws1.id),
        channel_id=str(ch_private.id),
        seq=1,
        author_id=str(alice.id),
        text="Confidential CEO compensation plan",
    ).insert()
    m_ws2 = await Message(
        workspace_id=str(ws2.id),
        channel_id=str(ch_ws2.id),
        seq=1,
        author_id=str(bob.id),
        text="Globex secret acquisition target",
    ).insert()

    # 1. Worker async chunking + per-tenant FAISS indexing
    for msg in [m1, m2, m3, m_priv]:
        res = await index_message_chunk({}, str(ws1.id), msg.channel_id, str(msg.id))
        assert res["indexed"] is True
    res_ws2 = await index_message_chunk({}, str(ws2.id), m_ws2.channel_id, str(m_ws2.id))
    assert res_ws2["indexed"] is True

    ws1_chunks = await MessageChunk.find({"workspace_id": str(ws1.id)}).to_list()
    ws2_chunks = await MessageChunk.find({"workspace_id": str(ws2.id)}).to_list()
    assert len(ws1_chunks) == 2  # 1 chunk for ch_public (3 msgs), 1 chunk for ch_private
    assert len(ws2_chunks) == 1

    # Login Carol (member in ws1)
    token_c = (
        await ai_app.post(
            "/api/v1/auth/login",
            headers={"X-Workspace-Slug": "acme"},
            json={"email": "carol@acme.test", "password": "StrongPass123!"},
        )
    ).json()["access_token"]
    headers_c = {"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_c}"}

    # 2. Catch Me Up SSE streams unread messages (seq 2 & 3) and caches in Redis
    sse1 = await ai_app.post(
        f"/api/channels/{ch_public.id}/catch-me-up",
        headers=headers_c,
    )
    assert sse1.status_code == 200
    assert sse1.headers["content-type"].startswith("text/event-stream")
    events1 = _parse_sse(sse1.text)
    meta1 = next(data for name, data in events1 if name == "meta")
    assert meta1["cached"] is False
    assert meta1["unread_count"] == 2
    full_summary1 = "".join(data["delta"] for name, data in events1 if name == "token")
    assert "Kubernetes deploy" in full_summary1
    assert "coffee" not in full_summary1  # seq 1 already read

    cache_val = await clients.redis_client.get(
        catchup_cache_key(str(ws1.id), str(ch_public.id), 1, 3)
    )
    assert cache_val == full_summary1

    # Second call hits Redis cache
    sse2 = await ai_app.post(
        f"/api/channels/{ch_public.id}/catch-me-up",
        headers=headers_c,
    )
    events2 = _parse_sse(sse2.text)
    meta2 = next(data for name, data in events2 if name == "meta")
    assert meta2["cached"] is True

    # 3. Ask Workspace RAG strictly scoped to Carol's accessible channels in ws1
    ask_res = await ai_app.post(
        "/api/workspace/ask",
        headers=headers_c,
        json={"query": "Kubernetes deploy CEO compensation Globex acquisition", "top_k": 5},
    )
    assert ask_res.status_code == 200
    ask_events = _parse_sse(ask_res.text)
    citations = next(data["citations"] for name, data in ask_events if name == "citations")
    assert len(citations) == 1
    assert citations[0]["channel_id"] == str(ch_public.id)
    assert "CEO compensation" not in citations[0]["excerpt"]
    assert "Globex" not in citations[0]["excerpt"]

    # Carol cannot run catch-me-up on private #leadership channel she isn't a member of
    forbidden_catchup = await ai_app.post(
        f"/api/channels/{ch_private.id}/catch-me-up",
        headers=headers_c,
    )
    assert forbidden_catchup.status_code == 403
