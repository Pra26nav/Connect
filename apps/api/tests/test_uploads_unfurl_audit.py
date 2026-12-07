import asyncio
import socket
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
    AuditEvent,
    Channel,
    ChannelMember,
    Membership,
    Message,
    Notification,
    User,
    Workspace,
)
from connect_api.ratelimit import consume_token_bucket
from connect_api.security import hash_password
from connect_worker.tasks import send_missed_mention_digests, unfurl_message_links
from connect_worker.unfurl import (
    UNFURL_CACHE_TTL_SECONDS,
    SSRFBlockedError,
    validate_url_ssrf,
)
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
async def api_env() -> AsyncIterator[httpx.AsyncClient]:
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


async def _seed_basic() -> dict[str, Any]:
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
    await ChannelMember(
        workspace_id=str(ws.id), channel_id=str(ch.id), user_id=str(carol.id)
    ).insert()
    return {"ws": ws, "alice": alice, "carol": carol, "ch": ch}


def test_notification_ttl_and_audit_timeseries_configs() -> None:
    ttl_indexes = [
        idx
        for idx in Notification.Settings.indexes
        if idx.document.get("name") == "ttl_notifications_30d"
    ]
    assert len(ttl_indexes) == 1
    assert ttl_indexes[0].document["expireAfterSeconds"] == 30 * 24 * 60 * 60

    ts_cfg = AuditEvent.Settings.timeseries
    assert ts_cfg.time_field == "occurred_at"
    assert ts_cfg.meta_field == "meta"


@pytest.mark.asyncio
async def test_presigned_upload_validation_and_audit_log(
    api_env: httpx.AsyncClient,
) -> None:
    seeded = await _seed_basic()
    ws: Workspace = seeded["ws"]

    login_res = await api_env.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "alice@acme.test", "password": "StrongPass123!"},
    )
    token_a = login_res.json()["access_token"]
    headers = {"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"}

    # Valid image presign
    ok_res = await api_env.post(
        "/api/v1/uploads/presign",
        headers=headers,
        json={"filename": "../diagram.png", "content_type": "image/png", "size_bytes": 1024},
    )
    assert ok_res.status_code == 200
    body = ok_res.json()
    assert body["key"].startswith(f"workspaces/{ws.id}/uploads/")
    assert body["key"].endswith("/diagram.png")
    assert "X-Amz-Signature=" in body["upload_url"]

    # Disallowed MIME type
    bad_mime = await api_env.post(
        "/api/v1/uploads/presign",
        headers=headers,
        json={
            "filename": "malware.exe",
            "content_type": "application/x-msdownload",
            "size_bytes": 100,
        },
    )
    assert bad_mime.status_code == 400

    # Oversized file (> 25 MiB)
    too_big = await api_env.post(
        "/api/v1/uploads/presign",
        headers=headers,
        json={
            "filename": "huge.png",
            "content_type": "image/png",
            "size_bytes": 30 * 1024 * 1024,
        },
    )
    assert too_big.status_code == 400

    # Verify audit events recorded for auth.login and upload.presigned
    audit_res = await api_env.get("/api/v1/audit-events", headers=headers)
    assert audit_res.status_code == 200
    actions = {e["action"] for e in audit_res.json()}
    assert {"auth.login", "upload.presigned"}.issubset(actions)


@pytest.mark.asyncio
async def test_ssrf_blocking_and_worker_unfurl_24h_redis_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mongo_client = _CompatMockClient()
    redis_client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    await init_beanie(database=mongo_client["connect_test"], document_models=ALL_DOCUMENTS)
    clients.mongo_client = mongo_client
    clients.redis_client = redis_client

    # Block private, loopback, metadata, IPv4-mapped IPv6, and bad schemes
    blocked_urls = [
        "http://127.0.0.1:8000/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "http://[::ffff:127.0.0.1]/",
        "file:///etc/passwd",
    ]
    for url in blocked_urls:
        with pytest.raises(SSRFBlockedError):
            await validate_url_ssrf(url)

    # DNS resolution returning private IP must also be blocked
    async def _private_getaddrinfo(*_args: object, **_kwargs: object) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.50", 80))]

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "getaddrinfo", _private_getaddrinfo)
    with pytest.raises(SSRFBlockedError):
        await validate_url_ssrf("https://internal.evil.example/secret")

    # Public IP DNS resolution + mocked HTML fetch + 24h Redis cache
    async def _public_getaddrinfo(*_args: object, **_kwargs: object) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(loop, "getaddrinfo", _public_getaddrinfo)

    fetch_count = 0

    def _handler(_request: httpx.Request) -> httpx.Response:
        nonlocal fetch_count
        fetch_count += 1
        html = (
            '<html><head><meta property="og:title" content="Example Domain"/>'
            '<meta property="og:description" content="Public page"/></head></html>'
        )
        return httpx.Response(200, headers={"content-type": "text/html"}, text=html)

    seeded = await _seed_basic()
    ws: Workspace = seeded["ws"]
    ch: Channel = seeded["ch"]
    alice: User = seeded["alice"]

    msg = await Message(
        workspace_id=str(ws.id),
        channel_id=str(ch.id),
        seq=1,
        author_id=str(alice.id),
        text="Check https://example.com/article",
    ).insert()

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as mock_http:
        res1 = await unfurl_message_links(
            {"http_client": mock_http, "redis_client": redis_client},
            str(ws.id),
            str(ch.id),
            str(msg.id),
            ["https://example.com/article"],
        )
        assert res1["unfurled"] == 1
        assert fetch_count == 1

        # Second call uses 24h Redis cache (fetch_count stays 1)
        res2 = await unfurl_message_links(
            {"http_client": mock_http, "redis_client": redis_client},
            str(ws.id),
            str(ch.id),
            str(msg.id),
            ["https://example.com/article"],
        )
        assert res2["unfurled"] == 1
        assert fetch_count == 1

    updated_msg = await Message.get(msg.id)
    assert updated_msg is not None
    assert updated_msg.unfurls[0].title == "Example Domain"

    keys = await redis_client.keys("unfurl:v1:*")
    assert len(keys) == 1
    ttl = await redis_client.ttl(keys[0])
    assert 0 < ttl <= UNFURL_CACHE_TTL_SECONDS

    await redis_client.aclose()
    clients.mongo_client = None
    clients.redis_client = None


@pytest.mark.asyncio
async def test_notifications_mute_digest_cron_and_rate_limiting(
    api_env: httpx.AsyncClient,
) -> None:
    seeded = await _seed_basic()
    ws: Workspace = seeded["ws"]
    ch: Channel = seeded["ch"]

    token_a = (
        await api_env.post(
            "/api/v1/auth/login",
            headers={"X-Workspace-Slug": "acme"},
            json={"email": "alice@acme.test", "password": "StrongPass123!"},
        )
    ).json()["access_token"]
    token_c = (
        await api_env.post(
            "/api/v1/auth/login",
            headers={"X-Workspace-Slug": "acme"},
            json={"email": "carol@acme.test", "password": "StrongPass123!"},
        )
    ).json()["access_token"]

    headers_a = {"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_a}"}
    headers_c = {"X-Workspace-Slug": "acme", "Authorization": f"Bearer {token_c}"}

    # 1. Mention @carol while unmuted -> creates Notification
    m1 = await api_env.post(
        f"/api/v1/channels/{ch.id}/messages",
        headers=headers_a,
        json={"text": "Hey @carol please review"},
    )
    assert m1.status_code == 201

    notifs = (await api_env.get("/api/v1/notifications?unread_only=true", headers=headers_c)).json()
    assert len(notifs) == 1
    assert notifs[0]["kind"] == "mention"

    # 2. Digest cron sends email once and marks digest_sent_at
    sent_emails: list[dict[str, Any]] = []

    async def _fake_email_sender(**kwargs: Any) -> None:
        sent_emails.append(kwargs)

    digest_res1 = await send_missed_mention_digests(
        {"digest_min_age_seconds": 0, "email_sender": _fake_email_sender}
    )
    assert digest_res1 == {"digests_sent": 1, "notifications_marked": 1}
    digest_res2 = await send_missed_mention_digests(
        {"digest_min_age_seconds": 0, "email_sender": _fake_email_sender}
    )
    assert digest_res2 == {"digests_sent": 0, "notifications_marked": 0}
    assert len(sent_emails) == 1

    # 3. Mute channel as Carol -> subsequent @carol mention does NOT create Notification
    mute_res = await api_env.patch(
        f"/api/v1/channels/{ch.id}/mute",
        headers=headers_c,
        json={"muted": True},
    )
    assert mute_res.status_code == 200
    assert mute_res.json()["muted"] is True

    await api_env.post(
        f"/api/v1/channels/{ch.id}/messages",
        headers=headers_a,
        json={"text": "Ping @carol while muted"},
    )
    notifs_after = (await api_env.get("/api/v1/notifications", headers=headers_c)).json()
    assert len(notifs_after) == 1

    # 4. Token-bucket rate limiter allows capacity then returns allowed=False
    r1 = await consume_token_bucket(
        bucket="test_bucket",
        workspace_id=str(ws.id),
        user_id="u1",
        capacity=2,
        refill_per_second=0.1,
    )
    r2 = await consume_token_bucket(
        bucket="test_bucket",
        workspace_id=str(ws.id),
        user_id="u1",
        capacity=2,
        refill_per_second=0.1,
    )
    r3 = await consume_token_bucket(
        bucket="test_bucket",
        workspace_id=str(ws.id),
        user_id="u1",
        capacity=2,
        refill_per_second=0.1,
    )
    assert r1.allowed is True
    assert r2.allowed is True
    assert r3.allowed is False
    assert r3.retry_after_seconds >= 1
