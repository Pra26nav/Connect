import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import fakeredis.aioredis
import httpx
import pytest
import pytest_asyncio
from beanie import init_beanie
from connect_api.db import clients
from connect_api.integrations import compute_webhook_signature, hash_api_key
from connect_api.main import create_app
from connect_api.models import (
    ALL_DOCUMENTS,
    Channel,
    ChannelMember,
    Membership,
    Message,
    Notification,
    ScheduledMessage,
    User,
    Workspace,
    WorkspaceApiKey,
)
from connect_api.security import hash_password
from connect_worker.tasks import process_scheduled_messages
from mongomock_motor import AsyncMongoMockClient


@pytest_asyncio.fixture
async def integ_app() -> AsyncIterator[httpx.AsyncClient]:
    mongo_client = AsyncMongoMockClient()
    redis_client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    db = mongo_client["connect_integ_test"]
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


async def _seed_workspaces() -> dict[str, object]:
    ws1 = await Workspace(slug="acme", name="Acme Corp", plan="pro").insert()
    ws2 = await Workspace(slug="globex", name="Globex Corp", plan="enterprise").insert()

    owner = await User(
        email="owner@acme.test",
        username="owner_acme",
        display_name="Owner Acme",
        password_hash=hash_password("StrongPass123!"),
    ).insert()
    member = await User(
        email="member@acme.test",
        username="member_acme",
        display_name="Member Acme",
        password_hash=hash_password("StrongPass123!"),
    ).insert()

    await Membership(workspace_id=str(ws1.id), user_id=str(owner.id), role="owner").insert()
    await Membership(workspace_id=str(ws1.id), user_id=str(member.id), role="member").insert()
    await Membership(workspace_id=str(ws2.id), user_id=str(owner.id), role="owner").insert()

    ch1 = await Channel(
        workspace_id=str(ws1.id),
        name="general",
        slug="general",
        channel_type="public",
        is_private=False,
        created_by=str(owner.id),
    ).insert()
    await ChannelMember(
        workspace_id=str(ws1.id), channel_id=str(ch1.id), user_id=str(owner.id)
    ).insert()
    await ChannelMember(
        workspace_id=str(ws1.id), channel_id=str(ch1.id), user_id=str(member.id)
    ).insert()

    return {"ws1": ws1, "ws2": ws2, "owner": owner, "member": member, "ch1": ch1}


@pytest.mark.asyncio
async def test_slash_commands_poll_remind_giphy_and_voting(
    integ_app: httpx.AsyncClient,
) -> None:
    seed = await _seed_workspaces()
    ch1: Channel = seed["ch1"]  # type: ignore[assignment]

    login_owner = await integ_app.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "owner@acme.test", "password": "StrongPass123!"},
    )
    owner_token = login_owner.json()["access_token"]
    owner_headers = {"X-Workspace-Slug": "acme", "Authorization": f"Bearer {owner_token}"}

    login_member = await integ_app.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "member@acme.test", "password": "StrongPass123!"},
    )
    member_headers = {
        "X-Workspace-Slug": "acme",
        "Authorization": f"Bearer {login_member.json()['access_token']}",
    }

    # 1. /poll command + voting
    poll_res = await integ_app.post(
        f"/api/v1/channels/{ch1.id}/commands",
        headers=owner_headers,
        json={"command_text": "/poll Team lunch? | Tacos | Sushi | Ramen"},
    )
    assert poll_res.status_code == 200
    poll_body = poll_res.json()
    assert poll_body["command"] == "poll"
    assert poll_body["status"] == "posted"
    poll_id = poll_body["message"]["poll_id"]
    assert poll_id
    assert poll_body["message"]["bot_name"] == "Poll Bot"
    assert len(poll_body["message"]["poll_data"]["options"]) == 3

    vote1 = await integ_app.post(
        f"/api/v1/channels/{ch1.id}/polls/{poll_id}/vote",
        headers=owner_headers,
        json={"option_index": 0},
    )
    assert vote1.status_code == 200
    assert vote1.json()["total_votes"] == 1

    vote2 = await integ_app.post(
        f"/api/v1/channels/{ch1.id}/polls/{poll_id}/vote",
        headers=member_headers,
        json={"option_index": 1},
    )
    assert vote2.status_code == 200
    assert vote2.json()["total_votes"] == 2
    assert vote2.json()["options"][1]["count"] == 1

    # 2. /giphy command
    giphy_res = await integ_app.post(
        f"/api/v1/channels/{ch1.id}/commands",
        headers=owner_headers,
        json={"command_text": "/giphy celebrate launch"},
    )
    assert giphy_res.status_code == 200
    giphy_body = giphy_res.json()
    assert giphy_body["command"] == "giphy"
    assert giphy_body["message"]["message_kind"] == "giphy"
    assert len(giphy_body["message"]["attachments"]) == 1
    assert giphy_body["message"]["attachments"][0]["url"].startswith("data:image/svg+xml")

    # 3. /remind command
    remind_res = await integ_app.post(
        f"/api/v1/channels/{ch1.id}/commands",
        headers=owner_headers,
        json={"command_text": "/remind in 15m Check deploy metrics"},
    )
    assert remind_res.status_code == 200
    remind_body = remind_res.json()
    assert remind_body["command"] == "remind"
    assert remind_body["status"] == "scheduled"
    assert remind_body["scheduled_message"]["kind"] == "reminder"
    assert "Check deploy metrics" in remind_body["scheduled_message"]["text"]


@pytest.mark.asyncio
async def test_hmac_webhooks_and_hashed_api_keys_with_rate_limit(
    integ_app: httpx.AsyncClient,
) -> None:
    seed = await _seed_workspaces()
    ch1: Channel = seed["ch1"]  # type: ignore[assignment]

    login_owner = await integ_app.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "owner@acme.test", "password": "StrongPass123!"},
    )
    owner_headers = {
        "X-Workspace-Slug": "acme",
        "Authorization": f"Bearer {login_owner.json()['access_token']}",
    }

    # Create HMAC webhook
    wh_res = await integ_app.post(
        "/api/v1/webhooks",
        headers=owner_headers,
        json={"channel_id": str(ch1.id), "name": "Deploy Bot"},
    )
    assert wh_res.status_code == 201
    wh = wh_res.json()
    secret = wh["signing_secret"]
    assert secret.startswith("whsec_")

    # List hides signing_secret
    wh_list = await integ_app.get("/api/v1/webhooks", headers=owner_headers)
    assert wh_list.status_code == 200
    assert wh_list.json()[0]["signing_secret"] is None

    # Invalid HMAC rejected
    payload_bytes = json.dumps({"text": "Deploy #42 succeeded", "username": "CI"}).encode("utf-8")
    bad_ingest = await integ_app.post(
        wh["ingest_path"],
        content=payload_bytes,
        headers={"Content-Type": "application/json", "X-Connect-Signature": "sha256=deadbeef"},
    )
    assert bad_ingest.status_code == 401

    # Cross-workspace header rejected even with valid HMAC
    valid_sig = compute_webhook_signature(secret, payload_bytes)
    cross_ws_ingest = await integ_app.post(
        wh["ingest_path"],
        content=payload_bytes,
        headers={
            "Content-Type": "application/json",
            "X-Workspace-Slug": "globex",
            "X-Connect-Signature": valid_sig,
        },
    )
    assert cross_ws_ingest.status_code == 403

    # Valid HMAC succeeds
    ok_ingest = await integ_app.post(
        wh["ingest_path"],
        content=payload_bytes,
        headers={"Content-Type": "application/json", "X-Connect-Signature": valid_sig},
    )
    assert ok_ingest.status_code == 201
    assert ok_ingest.json()["bot_name"] == "CI"
    assert ok_ingest.json()["message_kind"] == "webhook"

    # Workspace-scoped hashed API key with burst capacity = 2
    key_res = await integ_app.post(
        "/api/v1/api-keys",
        headers=owner_headers,
        json={
            "name": "Alert Bot Key",
            "rate_limit_capacity": 2,
            "rate_limit_refill_per_second": 0.1,
        },
    )
    assert key_res.status_code == 201
    key_data = key_res.json()
    raw_key = key_data["raw_key"]
    assert raw_key.startswith("ck_live_")

    # Stored document only saves SHA-256 hash
    stored_key = await WorkspaceApiKey.get(key_data["id"])
    assert stored_key is not None
    assert stored_key.key_hash == hash_api_key(raw_key)
    assert raw_key not in str(stored_key.model_dump())

    # Cross-workspace API key rejected
    cross_bot = await integ_app.get(
        "/api/v1/bot/channels",
        headers={"X-API-Key": raw_key, "X-Workspace-Slug": "globex"},
    )
    assert cross_bot.status_code == 403

    # Token bucket allows 2 calls, rate-limits 3rd with 429 + Retry-After
    bot1 = await integ_app.get("/api/v1/bot/channels", headers={"X-API-Key": raw_key})
    assert bot1.status_code == 200
    assert bot1.headers["X-RateLimit-Remaining"] == "1"

    bot2 = await integ_app.post(
        "/api/v1/bot/messages",
        headers={"X-API-Key": raw_key},
        json={"channel_id": str(ch1.id), "text": "CPU normal", "client_msg_id": "bot-1"},
    )
    assert bot2.status_code == 201
    assert bot2.headers["X-RateLimit-Remaining"] == "0"

    bot3 = await integ_app.post(
        "/api/v1/bot/messages",
        headers={"X-API-Key": raw_key},
        json={"channel_id": str(ch1.id), "text": "Rate limited", "client_msg_id": "bot-2"},
    )
    assert bot3.status_code == 429
    assert int(bot3.headers["Retry-After"]) >= 1

    # Revoking key immediately blocks usage
    del_key = await integ_app.delete(f"/api/v1/api-keys/{key_data['id']}", headers=owner_headers)
    assert del_key.status_code == 204
    revoked_call = await integ_app.get("/api/v1/bot/channels", headers={"X-API-Key": raw_key})
    assert revoked_call.status_code == 401


@pytest.mark.asyncio
async def test_scheduled_msgs_index_arq_worker_and_drafts(
    integ_app: httpx.AsyncClient,
) -> None:
    seed = await _seed_workspaces()
    ws1: Workspace = seed["ws1"]  # type: ignore[assignment]
    owner: User = seed["owner"]  # type: ignore[assignment]
    ch1: Channel = seed["ch1"]  # type: ignore[assignment]

    # Verify scheduled_msgs defines {status: 1, run_at: 1} index
    sched_indexes = getattr(ScheduledMessage.Settings, "indexes", [])
    assert any(
        list(idx.document["key"].items()) == [("status", 1), ("run_at", 1)]
        for idx in sched_indexes
    )

    login_owner = await integ_app.post(
        "/api/v1/auth/login",
        headers={"X-Workspace-Slug": "acme"},
        json={"email": "owner@acme.test", "password": "StrongPass123!"},
    )
    owner_headers = {
        "X-Workspace-Slug": "acme",
        "Authorization": f"Bearer {login_owner.json()['access_token']}",
    }

    # Create future scheduled message + due reminder row
    future_at = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    sched_future = await integ_app.post(
        "/api/v1/scheduled-messages",
        headers=owner_headers,
        json={
            "channel_id": str(ch1.id),
            "text": "Future standup",
            "run_at": future_at,
        },
    )
    assert sched_future.status_code == 201

    due_doc = await ScheduledMessage(
        workspace_id=str(ws1.id),
        channel_id=str(ch1.id),
        user_id=str(owner.id),
        text="⏰ Reminder: Ship v1.0",
        kind="reminder",
        run_at=datetime.now(UTC) - timedelta(seconds=10),
        status="pending",
        client_msg_id="due-reminder-1",
    ).insert()

    # Run ARQ worker job
    summary = await process_scheduled_messages({})
    assert summary["processed"] == 1
    assert summary["sent"] == 1
    assert summary["failed"] == 0

    reloaded_due = await ScheduledMessage.get(due_doc.id)
    assert reloaded_due is not None
    assert reloaded_due.status == "sent"
    assert reloaded_due.sent_message_id is not None

    # Idempotent: running again does not double-send
    summary_again = await process_scheduled_messages({})
    assert summary_again["processed"] == 0

    posted_msgs = await Message.find(
        {"workspace_id": str(ws1.id), "client_msg_id": "due-reminder-1"}
    ).to_list()
    assert len(posted_msgs) == 1
    assert posted_msgs[0].message_kind == "reminder"

    notifs = await Notification.find(
        {"workspace_id": str(ws1.id), "user_id": str(owner.id)}
    ).to_list()
    assert len(notifs) == 1

    # Future item remains pending and can be cancelled
    del_sched = await integ_app.delete(
        f"/api/v1/scheduled-messages/{sched_future.json()['id']}",
        headers=owner_headers,
    )
    assert del_sched.status_code == 204

    # Cross-device draft sync (upsert + fetch + clear)
    put_draft = await integ_app.put(
        "/api/v1/drafts",
        headers=owner_headers,
        json={"channel_id": str(ch1.id), "text": "WIP release notes"},
    )
    assert put_draft.status_code == 200
    assert put_draft.json()["text"] == "WIP release notes"

    get_drafts = await integ_app.get("/api/v1/drafts", headers=owner_headers)
    assert get_drafts.status_code == 200
    assert len(get_drafts.json()) == 1

    clear_draft = await integ_app.put(
        "/api/v1/drafts",
        headers=owner_headers,
        json={"channel_id": str(ch1.id), "text": ""},
    )
    assert clear_draft.status_code == 200
    assert clear_draft.json() is None
    after_clear = await integ_app.get("/api/v1/drafts", headers=owner_headers)
    assert after_clear.json() == []
