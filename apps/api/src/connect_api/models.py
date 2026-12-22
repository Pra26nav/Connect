import re
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from beanie import Document, Granularity, Indexed, TimeSeriesConfig
from pydantic import BaseModel, Field, field_validator
from pymongo import ASCENDING, DESCENDING, IndexModel
from tenant_core import TenantDocument

WorkspaceRole = Literal["owner", "admin", "member", "guest"]
WorkspacePlan = Literal["free", "pro", "enterprise"]
ChannelType = Literal["public", "private", "dm", "group_dm"]
AnalyticsEventType = Literal["message.sent", "reaction.added", "upload.presigned", "channel.joined"]
MessageKind = Literal["default", "poll", "giphy", "webhook", "reminder"]
ScheduledMessageKind = Literal["scheduled", "reminder"]
ScheduledMessageStatus = Literal["pending", "processing", "sent", "cancelled", "failed"]

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def utc_now() -> datetime:
    return datetime.now(UTC)


def _validate_hex_color(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    cleaned = value.strip()
    if not _HEX_COLOR_RE.match(cleaned):
        raise ValueError(f"Invalid hex color: {value!r}; expected #RRGGBB")
    return cleaned.lower()


class WorkspaceTheme(BaseModel):
    accent_color: str | None = None
    accent_hover_color: str | None = None
    sidebar_color: str | None = None
    sidebar_active_color: str | None = None
    logo_url: str | None = None

    @field_validator(
        "accent_color",
        "accent_hover_color",
        "sidebar_color",
        "sidebar_active_color",
    )
    @classmethod
    def check_hex(cls, value: str | None) -> str | None:
        return _validate_hex_color(value)

    @field_validator("logo_url")
    @classmethod
    def check_logo_url(cls, value: str | None) -> str | None:
        if value is None or value.strip() == "":
            return None
        cleaned = value.strip()
        if not (
            cleaned.startswith("https://")
            or cleaned.startswith("http://")
            or cleaned.startswith("/")
        ):
            raise ValueError("logo_url must start with https://, http://, or /")
        return cleaned


class Workspace(Document):
    slug: Annotated[str, Indexed(unique=True)]
    name: str
    plan: WorkspacePlan = "pro"
    theme: WorkspaceTheme = Field(default_factory=WorkspaceTheme)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "workspaces"


class User(Document):
    email: Annotated[str, Indexed(unique=True)]
    username: Annotated[str, Indexed(unique=True)]
    display_name: str
    password_hash: str = ""
    avatar_url: str | None = None
    is_active: bool = True
    created_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "users"


class Membership(TenantDocument):
    user_id: str
    role: WorkspaceRole = "member"
    title: str | None = None
    joined_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "memberships"
        indexes = [
            IndexModel(
                [("workspace_id", ASCENDING), ("user_id", ASCENDING)],
                unique=True,
                name="uniq_workspace_user",
            ),
            IndexModel(
                [("workspace_id", ASCENDING), ("role", ASCENDING)],
                name="idx_workspace_role",
            ),
        ]


class LastMessageSummary(BaseModel):
    message_id: str
    seq: int
    author_id: str
    text: str
    created_at: datetime


class Channel(TenantDocument):
    name: str
    slug: str
    topic: str | None = None
    description: str | None = None
    channel_type: ChannelType = "public"
    is_private: bool = False
    last_seq: int = 0
    last_message: LastMessageSummary | None = None
    dm_participant_ids: list[str] = Field(default_factory=list)
    created_by: str
    created_at: datetime = Field(default_factory=utc_now)
    archived_at: datetime | None = None

    class Settings:
        name = "channels"
        indexes = [
            IndexModel(
                [("workspace_id", ASCENDING), ("slug", ASCENDING)],
                unique=True,
                name="uniq_workspace_channel_slug",
            ),
            IndexModel(
                [
                    ("workspace_id", ASCENDING),
                    ("channel_type", ASCENDING),
                    ("created_at", DESCENDING),
                ],
                name="idx_workspace_channel_type_created",
            ),
        ]


class ChannelMember(TenantDocument):
    channel_id: str
    user_id: str
    last_read_seq: int = 0
    muted: bool = False
    joined_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "channel_members"
        indexes = [
            IndexModel(
                [("workspace_id", ASCENDING), ("channel_id", ASCENDING), ("user_id", ASCENDING)],
                unique=True,
                name="uniq_workspace_channel_user",
            ),
            IndexModel(
                [("workspace_id", ASCENDING), ("user_id", ASCENDING), ("channel_id", ASCENDING)],
                name="idx_workspace_user_channel",
            ),
        ]


class MessageAttachment(BaseModel):
    key: str
    filename: str
    content_type: str
    size_bytes: int
    url: str | None = None


class LinkUnfurl(BaseModel):
    url: str
    title: str | None = None
    description: str | None = None
    image: str | None = None
    site_name: str | None = None


class Message(TenantDocument):
    channel_id: str
    seq: int
    author_id: str
    text: str
    client_msg_id: str | None = None
    thread_root_id: str | None = None
    reply_count: int = 0
    reactions: dict[str, int] = Field(default_factory=dict)
    attachments: list[MessageAttachment] = Field(default_factory=list)
    unfurls: list[LinkUnfurl] = Field(default_factory=list)
    bot_name: str | None = None
    message_kind: MessageKind = "default"
    poll_id: str | None = None
    poll_data: dict[str, Any] | None = None
    schema_version: int = 1
    edited_at: datetime | None = None
    deleted_at: datetime | None = None
    is_deleted: bool = False
    created_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "messages"
        indexes = [
            IndexModel(
                [("workspace_id", ASCENDING), ("channel_id", ASCENDING), ("_id", DESCENDING)],
                name="idx_workspace_channel_cursor",
            ),
            IndexModel(
                [("workspace_id", ASCENDING), ("channel_id", ASCENDING), ("seq", ASCENDING)],
                unique=True,
                name="uniq_workspace_channel_seq",
            ),
            IndexModel(
                [("workspace_id", ASCENDING), ("thread_root_id", ASCENDING), ("_id", ASCENDING)],
                name="idx_workspace_thread_root",
            ),
            IndexModel(
                [("workspace_id", ASCENDING), ("author_id", ASCENDING), ("created_at", DESCENDING)],
                name="idx_workspace_author_created",
            ),
            IndexModel(
                [
                    ("workspace_id", ASCENDING),
                    ("channel_id", ASCENDING),
                    ("client_msg_id", ASCENDING),
                ],
                unique=True,
                partialFilterExpression={"client_msg_id": {"$type": "string"}},
                name="uniq_workspace_channel_client_msg_id",
            ),
        ]


class Reaction(TenantDocument):
    channel_id: str
    message_id: str
    user_id: str
    emoji: str
    created_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "reactions"
        indexes = [
            IndexModel(
                [
                    ("workspace_id", ASCENDING),
                    ("message_id", ASCENDING),
                    ("user_id", ASCENDING),
                    ("emoji", ASCENDING),
                ],
                unique=True,
                name="uniq_workspace_message_user_emoji",
            ),
            IndexModel(
                [("workspace_id", ASCENDING), ("channel_id", ASCENDING), ("user_id", ASCENDING)],
                name="idx_workspace_channel_user_reactions",
            ),
        ]


class MessageChunk(TenantDocument):
    channel_id: str
    channel_slug: str | None = None
    seq_start: int
    seq_end: int
    message_ids: list[str] = Field(default_factory=list)
    author_ids: list[str] = Field(default_factory=list)
    text: str
    embedding: list[float] = Field(default_factory=list)
    faiss_id: int
    created_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "message_chunks"
        indexes = [
            IndexModel(
                [("workspace_id", ASCENDING), ("channel_id", ASCENDING), ("seq_end", DESCENDING)],
                name="idx_workspace_channel_seq_end",
            ),
            IndexModel(
                [("workspace_id", ASCENDING), ("faiss_id", ASCENDING)],
                unique=True,
                name="uniq_workspace_faiss_id",
            ),
            IndexModel(
                [("workspace_id", ASCENDING), ("message_ids", ASCENDING)],
                name="idx_workspace_chunk_message_ids",
            ),
        ]


class DailyWorkspaceStats(TenantDocument):
    date: str  # YYYY-MM-DD (UTC)
    message_count: int = 0
    reaction_count: int = 0
    upload_count: int = 0
    active_user_ids: list[str] = Field(default_factory=list)
    channel_counts: dict[str, int] = Field(default_factory=dict)
    hourly_counts: dict[str, int] = Field(default_factory=dict)

    class Settings:
        name = "analytics_daily"
        indexes = [
            IndexModel(
                [("workspace_id", ASCENDING), ("date", ASCENDING)],
                unique=True,
                name="uniq_workspace_analytics_date",
            ),
        ]


class AnalyticsMeta(BaseModel):
    workspace_id: str
    event_type: AnalyticsEventType
    channel_id: str | None = None
    actor_id: str


class AnalyticsEvent(TenantDocument):
    occurred_at: datetime = Field(default_factory=utc_now)
    meta: AnalyticsMeta
    event_type: AnalyticsEventType
    channel_id: str | None = None
    actor_id: str

    class Settings:
        name = "analytics_events"
        timeseries = TimeSeriesConfig(
            time_field="occurred_at",
            meta_field="meta",
            granularity=Granularity.minutes,
            expire_after_seconds=180 * 24 * 60 * 60,
        )


class WorkspaceInvite(TenantDocument):
    code: str
    role: WorkspaceRole = "member"
    created_by: str
    expires_at: datetime
    max_uses: int | None = None
    uses: int = 0
    revoked: bool = False
    created_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "workspace_invites"
        indexes = [
            IndexModel(
                [("workspace_id", ASCENDING), ("code", ASCENDING)],
                unique=True,
                name="uniq_workspace_invite_code",
            ),
        ]


class Notification(TenantDocument):
    user_id: str
    channel_id: str
    message_id: str
    author_id: str
    kind: Literal["mention", "thread_reply", "channel_message"] = "mention"
    text_preview: str
    read_at: datetime | None = None
    digest_sent_at: datetime | None = None
    created_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "notifications"
        indexes = [
            IndexModel(
                [("created_at", ASCENDING)],
                expireAfterSeconds=30 * 24 * 60 * 60,
                name="ttl_notifications_30d",
            ),
            IndexModel(
                [
                    ("workspace_id", ASCENDING),
                    ("user_id", ASCENDING),
                    ("read_at", ASCENDING),
                    ("created_at", DESCENDING),
                ],
                name="idx_workspace_user_unread_notifications",
            ),
        ]


class AuditMeta(BaseModel):
    workspace_id: str
    actor_id: str
    action: str


class AuditEvent(TenantDocument):
    occurred_at: datetime = Field(default_factory=utc_now)
    meta: AuditMeta
    actor_id: str
    action: str
    target_type: str
    target_id: str | None = None
    ip_address: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)

    class Settings:
        name = "audit_events"
        timeseries = TimeSeriesConfig(
            time_field="occurred_at",
            meta_field="meta",
            granularity=Granularity.seconds,
            expire_after_seconds=365 * 24 * 60 * 60,
        )


class Poll(TenantDocument):
    channel_id: str
    message_id: str | None = None
    created_by: str
    question: str
    options: list[str]
    votes: dict[str, list[str]] = Field(default_factory=dict)
    closed: bool = False
    created_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "polls"
        indexes = [
            IndexModel(
                [
                    ("workspace_id", ASCENDING),
                    ("channel_id", ASCENDING),
                    ("created_at", DESCENDING),
                ],
                name="idx_workspace_channel_polls",
            ),
            IndexModel(
                [("workspace_id", ASCENDING), ("message_id", ASCENDING)],
                name="idx_workspace_message_poll",
            ),
        ]


class ScheduledMessage(TenantDocument):
    channel_id: str
    user_id: str
    text: str
    kind: ScheduledMessageKind = "scheduled"
    thread_root_id: str | None = None
    client_msg_id: str | None = None
    run_at: datetime
    status: ScheduledMessageStatus = "pending"
    sent_message_id: str | None = None
    error: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "scheduled_msgs"
        indexes = [
            IndexModel(
                [("status", ASCENDING), ("run_at", ASCENDING)],
                name="idx_scheduled_status_run_at",
            ),
            IndexModel(
                [
                    ("workspace_id", ASCENDING),
                    ("user_id", ASCENDING),
                    ("status", ASCENDING),
                    ("run_at", ASCENDING),
                ],
                name="idx_workspace_user_scheduled",
            ),
            IndexModel(
                [("workspace_id", ASCENDING), ("channel_id", ASCENDING), ("status", ASCENDING)],
                name="idx_workspace_channel_scheduled",
            ),
        ]


class MessageDraft(TenantDocument):
    channel_id: str
    user_id: str
    thread_root_id: str | None = None
    text: str = ""
    updated_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "drafts"
        indexes = [
            IndexModel(
                [
                    ("workspace_id", ASCENDING),
                    ("user_id", ASCENDING),
                    ("channel_id", ASCENDING),
                    ("thread_root_id", ASCENDING),
                ],
                unique=True,
                name="uniq_workspace_user_channel_draft",
            ),
        ]


class IncomingWebhook(TenantDocument):
    channel_id: str
    name: str
    description: str | None = None
    created_by: str
    signing_secret: str
    secret_preview: str
    is_active: bool = True
    last_triggered_at: datetime | None = None
    created_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "webhooks"
        indexes = [
            IndexModel(
                [
                    ("workspace_id", ASCENDING),
                    ("channel_id", ASCENDING),
                    ("created_at", DESCENDING),
                ],
                name="idx_workspace_channel_webhooks",
            ),
        ]


class WorkspaceApiKey(TenantDocument):
    name: str
    key_prefix: str
    key_hash: str
    scopes: list[str] = Field(default_factory=lambda: ["messages:write", "channels:read"])
    created_by: str
    rate_limit_capacity: int = 30
    rate_limit_refill_per_second: float = 1.0
    revoked: bool = False
    last_used_at: datetime | None = None
    created_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "api_keys"
        indexes = [
            IndexModel(
                [("key_hash", ASCENDING)],
                unique=True,
                name="uniq_api_key_hash",
            ),
            IndexModel(
                [("workspace_id", ASCENDING), ("created_at", DESCENDING)],
                name="idx_workspace_api_keys",
            ),
        ]


CanvasBlockType = Literal["markdown", "checklist"]


class CanvasChecklistItem(BaseModel):
    id: str
    text: str
    checked: bool = False


class CanvasBlock(BaseModel):
    id: str
    type: CanvasBlockType = "markdown"
    content: str = ""
    items: list[CanvasChecklistItem] = Field(default_factory=list)
    lock_owner: str | None = None
    lock_expires_at: datetime | None = None
    updated_by: str | None = None
    updated_at: datetime = Field(default_factory=utc_now)


class ChannelCanvas(TenantDocument):
    channel_id: str
    blocks: list[CanvasBlock] = Field(default_factory=list)
    lock_owner: str | None = None
    lock_expires_at: datetime | None = None
    version: int = 1
    updated_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "channel_canvases"
        indexes = [
            IndexModel(
                [("workspace_id", ASCENDING), ("channel_id", ASCENDING)],
                unique=True,
                name="uniq_workspace_channel_canvas",
            ),
        ]


ALL_DOCUMENTS: list[type[Document]] = [
    Workspace,
    User,
    Membership,
    Channel,
    ChannelMember,
    ChannelCanvas,
    Message,
    MessageChunk,
    Reaction,
    Poll,
    ScheduledMessage,
    MessageDraft,
    IncomingWebhook,
    WorkspaceApiKey,
    Notification,
    AuditEvent,
    DailyWorkspaceStats,
    AnalyticsEvent,
    WorkspaceInvite,
]
