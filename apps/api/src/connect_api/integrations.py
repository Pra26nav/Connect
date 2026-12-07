import hashlib
import hmac
import html
import re
import secrets
import shlex
import urllib.parse
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from beanie import PydanticObjectId
from tenant_core import TenantScopedRepository

from connect_api.config import get_settings
from connect_api.models import (
    Channel,
    IncomingWebhook,
    Message,
    MessageAttachment,
    Poll,
    ScheduledMessage,
    WorkspaceApiKey,
)
from connect_api.schemas import (
    PollOptionOut,
    PollOut,
    ScheduledMessageOut,
    SlashCommandOut,
)
from connect_api.ws.messages import send_channel_message
from connect_api.ws.pubsub import PubSubRoomManager

poll_repo = TenantScopedRepository(Poll)
message_repo = TenantScopedRepository(Message)
scheduled_repo = TenantScopedRepository(ScheduledMessage)
webhook_repo = TenantScopedRepository(IncomingWebhook)
api_key_repo = TenantScopedRepository(WorkspaceApiKey)
channel_repo = TenantScopedRepository(Channel)

_DURATION_RE = re.compile(r"^(?:me\s+)?in\s+(\d+)\s*([smhd])$", re.IGNORECASE)


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_api_key() -> tuple[str, str, str]:
    raw_key = f"ck_live_{secrets.token_urlsafe(32)}"
    return raw_key, raw_key[:16], hash_api_key(raw_key)


def generate_webhook_secret() -> tuple[str, str]:
    secret = f"whsec_{secrets.token_hex(24)}"
    preview = f"{secret[:10]}...{secret[-4:]}"
    return secret, preview


def compute_webhook_signature(secret: str, raw_body: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(secret: str, raw_body: bytes, provided_sig: str | None) -> bool:
    if not provided_sig:
        return False
    expected_prefixed = compute_webhook_signature(secret, raw_body)
    expected_raw = expected_prefixed.removeprefix("sha256=")
    candidate = provided_sig.strip()
    if candidate.startswith("sha256="):
        return hmac.compare_digest(candidate.lower(), expected_prefixed.lower())
    return hmac.compare_digest(candidate.lower(), expected_raw.lower())


def _build_poll_data(poll: Poll) -> dict[str, Any]:
    options_summary: list[dict[str, Any]] = []
    total_votes = 0
    for idx, label in enumerate(poll.options):
        voters = list(poll.votes.get(str(idx), []))
        count = len(voters)
        total_votes += count
        options_summary.append(
            {
                "index": idx,
                "text": label,
                "votes": voters,
                "count": count,
            }
        )
    return {
        "poll_id": str(poll.id),
        "question": poll.question,
        "options": options_summary,
        "total_votes": total_votes,
        "closed": poll.closed,
    }


def _poll_to_out(poll: Poll) -> PollOut:
    data = _build_poll_data(poll)
    return PollOut(
        id=str(poll.id),
        workspace_id=poll.workspace_id,
        channel_id=poll.channel_id,
        message_id=poll.message_id,
        question=poll.question,
        options=[PollOptionOut(**opt) for opt in data["options"]],
        total_votes=data["total_votes"],
        closed=poll.closed,
    )


def scheduled_to_out(doc: ScheduledMessage) -> ScheduledMessageOut:
    return ScheduledMessageOut(
        id=str(doc.id),
        workspace_id=doc.workspace_id,
        channel_id=doc.channel_id,
        user_id=doc.user_id,
        text=doc.text,
        kind=doc.kind,
        thread_root_id=doc.thread_root_id,
        run_at=doc.run_at,
        status=doc.status,
        sent_message_id=doc.sent_message_id,
        error=doc.error,
        created_at=doc.created_at,
    )


def _parse_poll_args(raw_args: str) -> tuple[str, list[str]]:
    cleaned = raw_args.strip()
    if not cleaned:
        raise ValueError('Usage: /poll Question | Option 1 | Option 2 (or /poll "Q" "A" "B")')

    if "|" in cleaned:
        parts = [p.strip() for p in cleaned.split("|") if p.strip()]
    else:
        try:
            parts = [p.strip() for p in shlex.split(cleaned) if p.strip()]
        except ValueError as exc:
            raise ValueError(f"Invalid quotes in /poll command: {exc}") from exc

    if len(parts) < 3:
        raise ValueError("Polls require a question and at least 2 options")
    if len(parts) > 11:
        raise ValueError("Polls support at most 10 options")
    return parts[0], parts[1:]


def _parse_remind_args(raw_args: str, *, now: datetime | None = None) -> tuple[datetime, str]:
    cleaned = raw_args.strip()
    if not cleaned:
        raise ValueError("Usage: /remind in 10m Check build status")

    current_time = now or datetime.now(UTC)

    # Support `/remind [me] in <N><s|m|h|d> <text>`
    match = re.match(
        r"^(?:me\s+)?in\s+(\d+)\s*([smhd])\s+(.+)$",
        cleaned,
        re.IGNORECASE | re.DOTALL,
    )
    if match:
        amount = int(match.group(1))
        unit = match.group(2).lower()
        text = match.group(3).strip()
        if amount <= 0 or not text:
            raise ValueError("Reminder delay must be positive and include reminder text")
        delta_map = {
            "s": timedelta(seconds=amount),
            "m": timedelta(minutes=amount),
            "h": timedelta(hours=amount),
            "d": timedelta(days=amount),
        }
        return current_time + delta_map[unit], text

    # Support `/remind <ISO-8601 datetime> <text>`
    tokens = cleaned.split(None, 1)
    if len(tokens) == 2:
        ts_raw, text = tokens[0], tokens[1].strip()
        try:
            parsed = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(
                "Invalid reminder time; use 'in 10m <text>' or '<ISO-datetime> <text>'"
            ) from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        if parsed <= current_time:
            raise ValueError("Reminder time must be in the future")
        if not text:
            raise ValueError("Reminder text cannot be empty")
        return parsed.astimezone(UTC), text

    raise ValueError("Usage: /remind in 10m Check build status")


def _build_giphy_svg_data_url(query: str) -> tuple[str, int]:
    escaped = html.escape(query[:48])
    palette = [
        ("#6366f1", "#ec4899"),
        ("#0ea5e9", "#10b981"),
        ("#f59e0b", "#ef4444"),
        ("#8b5cf6", "#06b6d4"),
    ]
    idx = sum(ord(ch) for ch in query) % len(palette)
    c1, c2 = palette[idx]
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="360" height="180" viewBox="0 0 360 180">'
        f"<defs><linearGradient id='g' x1='0%' y1='0%' x2='100%' y2='100%'>"
        f"<stop offset='0%' stop-color='{c1}'/><stop offset='100%' stop-color='{c2}'/>"
        f"</linearGradient></defs>"
        f"<rect width='360' height='180' rx='14' fill='url(#g)'/>"
        f"<rect x='14' y='14' width='68' height='22' rx='6' fill='rgba(0,0,0,0.45)'/>"
        f"<text x='48' y='29' text-anchor='middle' fill='#fff' "
        f"font-family='system-ui,sans-serif' font-size='11' font-weight='700'>GIPHY</text>"
        f"<text x='180' y='96' text-anchor='middle' fill='#fff' "
        f"font-family='system-ui,sans-serif' font-size='24' font-weight='700'>{escaped}</text>"
        f"<text x='180' y='128' text-anchor='middle' fill='rgba(255,255,255,0.88)' "
        f"font-family='system-ui,sans-serif' font-size='12'>Animated reaction clip</text>"
        f"</svg>"
    )
    encoded = urllib.parse.quote(svg, safe="")
    return f"data:image/svg+xml;utf8,{encoded}", len(svg.encode("utf-8"))


async def _resolve_giphy_media(
    query: str,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[str, str, int]:
    settings = get_settings()
    if settings.giphy_api_key:
        client = http_client or httpx.AsyncClient(timeout=5.0)
        close_after = http_client is None
        try:
            resp = await client.get(
                "https://api.giphy.com/v1/gifs/search",
                params={"api_key": settings.giphy_api_key, "q": query, "limit": 1, "rating": "pg"},
            )
            resp.raise_for_status()
            items = resp.json().get("data") or []
            if items:
                item = items[0]
                gif_url = item.get("images", {}).get("fixed_height", {}).get("url")
                if isinstance(gif_url, str) and gif_url.startswith("https://"):
                    return gif_url, "image/gif", 0
        except Exception:
            pass
        finally:
            if close_after:
                await client.aclose()

    data_url, byte_len = _build_giphy_svg_data_url(query)
    return data_url, "image/svg+xml", byte_len


async def execute_slash_command(
    *,
    workspace_id: str,
    channel_id: str,
    user_id: str,
    command_text: str,
    room_manager: PubSubRoomManager,
    client_msg_id: str | None = None,
    thread_root_id: str | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> SlashCommandOut:
    cleaned = command_text.strip()
    if not cleaned.startswith("/"):
        raise ValueError("Slash command must start with '/'")

    parts = cleaned.split(None, 1)
    cmd = parts[0].lstrip("/").lower()
    raw_args = parts[1] if len(parts) > 1 else ""

    if cmd == "poll":
        question, options = _parse_poll_args(raw_args)
        poll = Poll(
            workspace_id=workspace_id,
            channel_id=channel_id,
            created_by=user_id,
            question=question,
            options=options,
            votes={str(idx): [] for idx in range(len(options))},
        )
        inserted_poll = await poll_repo.insert(workspace_id, poll)
        poll_data = _build_poll_data(inserted_poll)
        msg_out, _ = await send_channel_message(
            workspace_id=workspace_id,
            channel_id=channel_id,
            author_id=user_id,
            text=f"📊 **Poll:** {question}",
            room_manager=room_manager,
            client_msg_id=client_msg_id,
            thread_root_id=thread_root_id,
            bot_name="Poll Bot",
            message_kind="poll",
            poll_id=str(inserted_poll.id),
            poll_data=poll_data,
        )
        await poll_repo.update_by_id(
            workspace_id,
            inserted_poll.id,
            {"$set": {"message_id": msg_out.id}},
        )
        return SlashCommandOut(
            command="poll",
            status="posted",
            detail=f"Created poll with {len(options)} options",
            message=msg_out,
        )

    if cmd == "remind":
        run_at, reminder_text = _parse_remind_args(raw_args)
        sched = ScheduledMessage(
            workspace_id=workspace_id,
            channel_id=channel_id,
            user_id=user_id,
            text=f"⏰ Reminder: {reminder_text}",
            kind="reminder",
            thread_root_id=thread_root_id,
            client_msg_id=client_msg_id,
            run_at=run_at,
            status="pending",
        )
        inserted_sched = await scheduled_repo.insert(workspace_id, sched)
        return SlashCommandOut(
            command="remind",
            status="scheduled",
            detail=f"Reminder scheduled for {run_at.isoformat()}",
            scheduled_message=scheduled_to_out(inserted_sched),
        )

    if cmd == "giphy":
        query = raw_args.strip()
        if not query:
            raise ValueError("Usage: /giphy <search terms>")
        media_url, content_type, size_bytes = await _resolve_giphy_media(
            query, http_client=http_client
        )
        slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-") or "gif"
        ext = "gif" if content_type == "image/gif" else "svg"
        attachment = MessageAttachment(
            key=f"giphy/{slug}-{secrets.token_hex(4)}.{ext}",
            filename=f"{query}.{ext}",
            content_type=content_type,
            size_bytes=max(1, size_bytes),
            url=media_url,
        )
        msg_out, _ = await send_channel_message(
            workspace_id=workspace_id,
            channel_id=channel_id,
            author_id=user_id,
            text=f"/giphy {query}",
            room_manager=room_manager,
            client_msg_id=client_msg_id,
            thread_root_id=thread_root_id,
            attachments=[attachment],
            bot_name="Giphy Bot",
            message_kind="giphy",
        )
        return SlashCommandOut(
            command="giphy",
            status="posted",
            detail=f"Posted GIF for '{query}'",
            message=msg_out,
        )

    raise ValueError(f"Unsupported slash command '/{cmd}'. Supported: /poll, /remind, /giphy")


async def vote_on_poll(
    *,
    workspace_id: str,
    channel_id: str,
    poll_id: str,
    user_id: str,
    option_index: int,
    room_manager: PubSubRoomManager,
) -> PollOut:
    try:
        poll_oid = PydanticObjectId(poll_id)
    except Exception as exc:
        raise ValueError("Invalid poll_id") from exc

    poll = await poll_repo.find_one(
        workspace_id,
        {"_id": poll_oid, "channel_id": channel_id},
    )
    if poll is None:
        raise LookupError("Poll not found")
    if poll.closed:
        raise ValueError("Poll is closed")
    if option_index < 0 or option_index >= len(poll.options):
        raise ValueError("Invalid option_index")

    new_votes: dict[str, list[str]] = {
        str(i): [uid for uid in poll.votes.get(str(i), []) if uid != user_id]
        for i in range(len(poll.options))
    }
    target_key = str(option_index)
    already_voted_same = user_id in poll.votes.get(target_key, [])
    if not already_voted_same:
        new_votes[target_key].append(user_id)

    poll.votes = new_votes
    await poll_repo.update_by_id(
        workspace_id,
        poll.id,
        {"$set": {"votes": new_votes}},
    )

    poll_data = _build_poll_data(poll)
    if poll.message_id:
        updated_msg = await message_repo.update_by_id(
            workspace_id,
            poll.message_id,
            {"$set": {"poll_data": poll_data}},
        )
        if updated_msg is not None:
            from connect_api.ws.messages import message_to_out

            out = message_to_out(updated_msg)
            await room_manager.publish(
                workspace_id,
                channel_id,
                {
                    "type": "message.updated",
                    "workspace_id": workspace_id,
                    "channel_id": channel_id,
                    "message": out.model_dump(mode="json"),
                },
            )

    return _poll_to_out(poll)
