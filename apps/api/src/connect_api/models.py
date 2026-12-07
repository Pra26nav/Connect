from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from beanie import Document, Granularity, Indexed, TimeSeriesConfig
from pydantic import BaseModel, Field
from pymongo import ASCENDING, DESCENDING, IndexModel
from tenant_core import TenantDocument

WorkspaceRole = Literal["owner", "admin", "member", "guest"]
WorkspacePlan = Literal["free", "pro", "enterprise"]
ChannelType = Literal["public", "private", "dm", "group_dm"]


def utc_now() -> datetime:
    return datetime.now(UTC)


class Workspace(Document):
    slug: Annotated[str, Indexed(unique=True)]
    name: str
    plan: WorkspacePlan = "pro"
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


ALL_DOCUMENTS: list[type[Document]] = [
    Workspace,
    User,
    Membership,
    Channel,
    ChannelMember,
    Message,
    MessageChunk,
    Reaction,
    Notification,
    AuditEvent,
    WorkspaceInvite,
]
