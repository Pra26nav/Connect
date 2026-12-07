import re
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from beanie import PydanticObjectId
from pymongo import DESCENDING
from tenant_core import TenantScopedRepository

from connect_api.config import Settings, get_settings
from connect_api.deps import AuthContext
from connect_api.models import Channel, ChannelMember, Membership, Message, User
from connect_api.schemas import SearchHitOut, SearchOut

MEILI_MESSAGES_INDEX = "messages"
FILTERABLE_ATTRIBUTES = [
    "workspace_id",
    "channel_id",
    "channel_slug",
    "author_id",
    "author_username",
    "created_at_ts",
    "is_deleted",
]
SORTABLE_ATTRIBUTES = ["created_at_ts", "seq"]

_FROM_RE = re.compile(r"(?:^|\s)from:@?([A-Za-z0-9_-]+)(?=\s|$)", re.IGNORECASE)
_IN_RE = re.compile(r"(?:^|\s)in:#?([A-Za-z0-9_-]+)(?=\s|$)", re.IGNORECASE)
_BEFORE_TOKEN_RE = re.compile(r"(?:^|\s)before:(\S+)(?=\s|$)", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")

channel_repo = TenantScopedRepository(Channel)
channel_member_repo = TenantScopedRepository(ChannelMember)
membership_repo = TenantScopedRepository(Membership)
message_repo = TenantScopedRepository(Message)


@dataclass(frozen=True)
class ParsedSearchQuery:
    text_query: str
    from_username: str | None = None
    in_channel_slug: str | None = None
    before_dt: datetime | None = None


def parse_search_query(raw_query: str) -> ParsedSearchQuery:
    from_match = _FROM_RE.search(raw_query)
    in_match = _IN_RE.search(raw_query)
    before_match = _BEFORE_TOKEN_RE.search(raw_query)

    from_username = from_match.group(1).lower() if from_match else None
    in_channel_slug = in_match.group(1).lower() if in_match else None

    before_dt: datetime | None = None
    if before_match:
        raw_date = before_match.group(1)
        m = _ISO_DATE_RE.match(raw_date)
        if not m:
            raise ValueError(f"Invalid before: filter {raw_date!r}; expected YYYY-MM-DD")
        year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            before_dt = datetime(year, month, day, tzinfo=UTC)
        except ValueError as exc:
            raise ValueError(f"Invalid calendar date in before:{raw_date}") from exc

    cleaned = _FROM_RE.sub(" ", raw_query)
    cleaned = _IN_RE.sub(" ", cleaned)
    cleaned = _BEFORE_TOKEN_RE.sub(" ", cleaned)
    text_query = " ".join(cleaned.split())

    return ParsedSearchQuery(
        text_query=text_query,
        from_username=from_username,
        in_channel_slug=in_channel_slug,
        before_dt=before_dt,
    )


async def _get_accessible_channels(auth: AuthContext) -> dict[str, Channel]:
    memberships = await channel_member_repo.find_many(
        auth.workspace_id,
        {"user_id": auth.user_id},
    )
    joined_oids: list[PydanticObjectId] = []
    for cm in memberships:
        with suppress(Exception):
            joined_oids.append(PydanticObjectId(cm.channel_id))

    if auth.role == "guest":
        channels = (
            await channel_repo.find_many(auth.workspace_id, {"_id": {"$in": joined_oids}})
            if joined_oids
            else []
        )
    else:
        channels = await channel_repo.find_many(
            auth.workspace_id,
            {"$or": [{"channel_type": "public"}, {"_id": {"$in": joined_oids}}]},
        )
    return {str(ch.id): ch for ch in channels}


def _quote_meili(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def build_meilisearch_filter(
    *,
    workspace_id: str,
    accessible_channel_ids: list[str],
    author_id: str | None = None,
    channel_id: str | None = None,
    before_dt: datetime | None = None,
) -> str:
    clauses = [
        f"workspace_id = {_quote_meili(workspace_id)}",
        "is_deleted = false",
    ]
    if channel_id is not None:
        clauses.append(f"channel_id = {_quote_meili(channel_id)}")
    else:
        ids_csv = ", ".join(_quote_meili(cid) for cid in accessible_channel_ids)
        clauses.append(f"channel_id IN [{ids_csv}]")

    if author_id is not None:
        clauses.append(f"author_id = {_quote_meili(author_id)}")

    if before_dt is not None:
        clauses.append(f"created_at_ts < {int(before_dt.timestamp())}")

    return " AND ".join(clauses)


async def search_workspace_messages(
    *,
    auth: AuthContext,
    raw_query: str,
    limit: int = 20,
    http_client: httpx.AsyncClient | None = None,
    settings: Settings | None = None,
) -> SearchOut:
    parsed = parse_search_query(raw_query)
    cfg = settings or get_settings()

    accessible_channels = await _get_accessible_channels(auth)
    if not accessible_channels:
        return SearchOut(query=raw_query, hits=[], total=0, filter_applied="no_channels")

    target_channel_id: str | None = None
    if parsed.in_channel_slug is not None:
        matched = next(
            (ch for ch in accessible_channels.values() if ch.slug == parsed.in_channel_slug),
            None,
        )
        if matched is None:
            return SearchOut(query=raw_query, hits=[], total=0, filter_applied="channel_not_found")
        target_channel_id = str(matched.id)

    target_author_id: str | None = None
    if parsed.from_username is not None:
        user = await User.find_one(User.username == parsed.from_username)
        if user is None:
            return SearchOut(query=raw_query, hits=[], total=0, filter_applied="user_not_found")
        member = await membership_repo.find_one(auth.workspace_id, {"user_id": str(user.id)})
        if member is None:
            return SearchOut(query=raw_query, hits=[], total=0, filter_applied="user_not_in_ws")
        target_author_id = str(user.id)

    filter_expr = build_meilisearch_filter(
        workspace_id=auth.workspace_id,
        accessible_channel_ids=list(accessible_channels.keys()),
        author_id=target_author_id,
        channel_id=target_channel_id,
        before_dt=parsed.before_dt,
    )

    # Try Meilisearch first
    try:
        async with (
            httpx.AsyncClient() if http_client is None else _noop_cm(http_client)
        ) as client:
            resp = await client.post(
                f"{cfg.meilisearch_url}/indexes/{MEILI_MESSAGES_INDEX}/search",
                headers={"Authorization": f"Bearer {cfg.meilisearch_master_key}"},
                json={
                    "q": parsed.text_query,
                    "filter": filter_expr,
                    "limit": limit,
                    "sort": ["created_at_ts:desc"],
                    "attributesToHighlight": ["text"],
                },
                timeout=3.0,
            )
            if resp.status_code == 200:
                data = resp.json()
                raw_hits = data.get("hits", [])
                hits = [
                    SearchHitOut(
                        id=str(h["id"]),
                        workspace_id=str(h["workspace_id"]),
                        channel_id=str(h["channel_id"]),
                        channel_slug=h.get("channel_slug")
                        or (
                            accessible_channels[str(h["channel_id"])].slug
                            if str(h["channel_id"]) in accessible_channels
                            else None
                        ),
                        seq=int(h.get("seq", 0)),
                        author_id=str(h["author_id"]),
                        author_username=h.get("author_username"),
                        text=str(h.get("text", "")),
                        highlighted_text=(h.get("_formatted") or {}).get("text"),
                        thread_root_id=h.get("thread_root_id"),
                        created_at=h["created_at"],
                    )
                    for h in raw_hits
                    if str(h.get("workspace_id")) == auth.workspace_id
                ]
                return SearchOut(
                    query=raw_query,
                    hits=hits,
                    total=int(data.get("estimatedTotalHits", len(hits))),
                    filter_applied=filter_expr,
                )
    except (httpx.ConnectError, httpx.TimeoutException):
        pass

    # Fallback to tenant-scoped MongoDB query if Meilisearch service is offline
    mongo_filter: dict[str, object] = {"is_deleted": False}
    if target_channel_id is not None:
        mongo_filter["channel_id"] = target_channel_id
    else:
        mongo_filter["channel_id"] = {"$in": list(accessible_channels.keys())}
    if target_author_id is not None:
        mongo_filter["author_id"] = target_author_id
    if parsed.before_dt is not None:
        mongo_filter["created_at"] = {"$lt": parsed.before_dt}
    if parsed.text_query:
        escaped_re = re.escape(parsed.text_query)
        mongo_filter["text"] = {"$regex": escaped_re, "$options": "i"}

    rows = await message_repo.find_many(
        auth.workspace_id,
        mongo_filter,
        sort=[("created_at", DESCENDING)],
        limit=limit,
    )
    hits = [
        SearchHitOut(
            id=str(m.id),
            workspace_id=m.workspace_id,
            channel_id=m.channel_id,
            channel_slug=accessible_channels[m.channel_id].slug
            if m.channel_id in accessible_channels
            else None,
            seq=m.seq,
            author_id=m.author_id,
            text=m.text,
            thread_root_id=m.thread_root_id,
            created_at=m.created_at,
        )
        for m in rows
    ]
    return SearchOut(
        query=raw_query,
        hits=hits,
        total=len(hits),
        filter_applied=filter_expr,
    )


class _noop_cm:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def __aenter__(self) -> httpx.AsyncClient:
        return self._client

    async def __aexit__(self, *_args: object) -> None:
        return None
