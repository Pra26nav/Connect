from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from connect_api.models import (
    CanvasBlockType,
    ChannelType,
    LastMessageSummary,
    LinkUnfurl,
    MessageAttachment,
    MessageKind,
    ScheduledMessageKind,
    ScheduledMessageStatus,
    WorkspacePlan,
    WorkspaceRole,
    WorkspaceTheme,
)


class WorkspaceOut(BaseModel):
    id: str
    slug: str
    name: str
    plan: WorkspacePlan
    theme: WorkspaceTheme = Field(default_factory=WorkspaceTheme)
    created_at: datetime
    updated_at: datetime


class UserOut(BaseModel):
    id: str
    email: str
    username: str
    display_name: str
    avatar_url: str | None = None
    is_active: bool
    created_at: datetime


class MembershipOut(BaseModel):
    id: str
    workspace_id: str
    user_id: str
    role: WorkspaceRole
    title: str | None = None
    joined_at: datetime
    user: UserOut | None = None


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    username: str = Field(min_length=2, max_length=64)
    display_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=128)
    invite_code: str | None = None


class LoginRequest(BaseModel):
    email: str
    password: str


class DemoLoginRequest(BaseModel):
    workspace_slug: str | None = None
    email: str | None = None
    role: WorkspaceRole | None = None


class AuthTokenOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserOut
    membership: MembershipOut


class MeOut(BaseModel):
    user: UserOut
    membership: MembershipOut
    permissions: list[str]


class CreateInviteIn(BaseModel):
    role: WorkspaceRole = "member"
    expires_in_hours: int = Field(default=72, ge=1, le=720)
    max_uses: int | None = Field(default=None, ge=1, le=1000)


class InviteOut(BaseModel):
    id: str
    workspace_id: str
    code: str
    invite_path: str
    role: WorkspaceRole
    expires_at: datetime
    max_uses: int | None = None
    uses: int
    revoked: bool
    created_at: datetime


class ChannelOut(BaseModel):
    id: str
    workspace_id: str
    name: str
    slug: str
    topic: str | None = None
    description: str | None = None
    channel_type: ChannelType
    is_private: bool
    last_seq: int
    last_message: LastMessageSummary | None = None
    dm_participant_ids: list[str] = Field(default_factory=list)
    last_read_seq: int = 0
    unread_count: int = 0
    is_member: bool = False
    muted: bool = False
    created_by: str
    created_at: datetime


class CreateChannelIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    topic: str | None = None
    description: str | None = None
    channel_type: ChannelType = "public"
    dm_participant_ids: list[str] = Field(default_factory=list)


class ChannelMemberOut(BaseModel):
    id: str
    workspace_id: str
    channel_id: str
    user_id: str
    last_read_seq: int
    muted: bool
    joined_at: datetime


class MarkReadIn(BaseModel):
    last_read_seq: int | None = Field(default=None, ge=0)


class MessageOut(BaseModel):
    id: str
    workspace_id: str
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
    created_at: datetime


class CreateMessageIn(BaseModel):
    text: str = Field(min_length=1)
    client_msg_id: str | None = Field(default=None, min_length=1, max_length=128)
    thread_root_id: str | None = None
    attachments: list[MessageAttachment] = Field(default_factory=list)


class UpdateMessageIn(BaseModel):
    text: str = Field(min_length=1)


class CursorPageOut(BaseModel):
    items: list[MessageOut]
    has_more: bool
    next_cursor: str | None = None


class ToggleReactionIn(BaseModel):
    emoji: str = Field(min_length=1, max_length=16)


class ReactionToggleOut(BaseModel):
    message_id: str
    emoji: str
    active: bool
    reactions: dict[str, int]


class PresenceOut(BaseModel):
    statuses: dict[str, Literal["online", "away", "offline"]]


class PresignUploadIn(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=3, max_length=128)
    size_bytes: int = Field(gt=0)
    channel_id: str | None = None


class PresignUploadOut(BaseModel):
    key: str
    filename: str
    content_type: str
    size_bytes: int
    upload_url: str
    get_url: str
    expires_in: int


class MuteChannelIn(BaseModel):
    muted: bool


class NotificationOut(BaseModel):
    id: str
    workspace_id: str
    user_id: str
    channel_id: str
    message_id: str
    author_id: str
    kind: Literal["mention", "thread_reply", "channel_message"]
    text_preview: str
    read_at: datetime | None = None
    digest_sent_at: datetime | None = None
    created_at: datetime


class AuditEventOut(BaseModel):
    id: str
    workspace_id: str
    occurred_at: datetime
    actor_id: str
    action: str
    target_type: str
    target_id: str | None = None
    ip_address: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class SearchHitOut(BaseModel):
    id: str
    workspace_id: str
    channel_id: str
    channel_slug: str | None = None
    seq: int
    author_id: str
    author_username: str | None = None
    text: str
    highlighted_text: str | None = None
    thread_root_id: str | None = None
    created_at: datetime


class SearchOut(BaseModel):
    query: str
    hits: list[SearchHitOut]
    total: int
    filter_applied: str


class AskWorkspaceIn(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    top_k: int = Field(default=5, ge=1, le=12)


class WorkspaceThemeUpdateIn(WorkspaceTheme):
    pass


class DailyAnalyticsPointOut(BaseModel):
    date: str
    message_count: int
    reaction_count: int
    upload_count: int
    dau: int
    hourly_counts: dict[str, int] = Field(default_factory=dict)


class ChannelActivityOut(BaseModel):
    channel_id: str
    channel_name: str
    channel_slug: str
    message_count: int


class AnalyticsTotalsOut(BaseModel):
    total_messages: int
    total_reactions: int
    total_uploads: int
    peak_dau: int
    avg_dau: float


class AdminAnalyticsOut(BaseModel):
    workspace_id: str
    days_window: int
    days: list[DailyAnalyticsPointOut]
    busiest_channels: list[ChannelActivityOut]
    totals: AnalyticsTotalsOut


class SlashCommandIn(BaseModel):
    command_text: str = Field(min_length=1, max_length=2000)
    client_msg_id: str | None = Field(default=None, min_length=1, max_length=128)
    thread_root_id: str | None = None


class PollVoteIn(BaseModel):
    option_index: int = Field(ge=0, le=9)


class PollOptionOut(BaseModel):
    index: int
    text: str
    votes: list[str]
    count: int


class PollOut(BaseModel):
    id: str
    workspace_id: str
    channel_id: str
    message_id: str | None = None
    question: str
    options: list[PollOptionOut]
    total_votes: int
    closed: bool = False


class ScheduledMessageIn(BaseModel):
    channel_id: str
    text: str = Field(min_length=1, max_length=4000)
    run_at: datetime
    kind: ScheduledMessageKind = "scheduled"
    thread_root_id: str | None = None
    client_msg_id: str | None = Field(default=None, min_length=1, max_length=128)


class ScheduledMessageOut(BaseModel):
    id: str
    workspace_id: str
    channel_id: str
    user_id: str
    text: str
    kind: ScheduledMessageKind
    thread_root_id: str | None = None
    run_at: datetime
    status: ScheduledMessageStatus
    sent_message_id: str | None = None
    error: str | None = None
    created_at: datetime


class SlashCommandOut(BaseModel):
    command: Literal["poll", "remind", "giphy"]
    status: Literal["posted", "scheduled"]
    detail: str
    message: MessageOut | None = None
    scheduled_message: ScheduledMessageOut | None = None


class DraftUpsertIn(BaseModel):
    channel_id: str
    thread_root_id: str | None = None
    text: str = Field(max_length=4000)


class DraftOut(BaseModel):
    id: str
    workspace_id: str
    channel_id: str
    user_id: str
    thread_root_id: str | None = None
    text: str
    updated_at: datetime


class CreateWebhookIn(BaseModel):
    channel_id: str
    name: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=200)


class WebhookOut(BaseModel):
    id: str
    workspace_id: str
    channel_id: str
    name: str
    description: str | None = None
    secret_preview: str
    signing_secret: str | None = None
    ingest_path: str
    is_active: bool
    last_triggered_at: datetime | None = None
    created_at: datetime


class WebhookIngestIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    username: str | None = Field(default=None, max_length=80)
    thread_root_id: str | None = None


class CreateApiKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    scopes: list[str] = Field(default_factory=lambda: ["messages:write", "channels:read"])
    rate_limit_capacity: int = Field(default=30, ge=1, le=500)
    rate_limit_refill_per_second: float = Field(default=1.0, gt=0.05, le=100.0)


class ApiKeyOut(BaseModel):
    id: str
    workspace_id: str
    name: str
    key_prefix: str
    raw_key: str | None = None
    scopes: list[str]
    rate_limit_capacity: int
    rate_limit_refill_per_second: float
    revoked: bool
    last_used_at: datetime | None = None
    created_at: datetime


class ApiKeyMessageIn(BaseModel):
    channel_id: str
    text: str = Field(min_length=1, max_length=4000)
    client_msg_id: str | None = Field(default=None, min_length=1, max_length=128)
    thread_root_id: str | None = None
    bot_name: str | None = Field(default=None, max_length=80)


class HuddleIceServerOut(BaseModel):
    urls: str | list[str]
    username: str | None = None
    credential: str | None = None


class HuddleConfigOut(BaseModel):
    ice_servers: list[HuddleIceServerOut]
    max_participants: int = 4


class CanvasChecklistItemIn(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    text: str = Field(max_length=500)
    checked: bool = False


class CanvasChecklistItemOut(BaseModel):
    id: str
    text: str
    checked: bool = False


class CanvasBlockIn(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    type: CanvasBlockType = "markdown"
    content: str = Field(default="", max_length=20000)
    items: list[CanvasChecklistItemIn] = Field(default_factory=list)


class CanvasBlockOut(BaseModel):
    id: str
    type: CanvasBlockType
    content: str
    items: list[CanvasChecklistItemOut] = Field(default_factory=list)
    lock_owner: str | None = None
    lock_expires_at: datetime | None = None
    updated_by: str | None = None
    updated_at: datetime


class CanvasOut(BaseModel):
    id: str
    workspace_id: str
    channel_id: str
    blocks: list[CanvasBlockOut]
    lock_owner: str | None = None
    lock_expires_at: datetime | None = None
    version: int
    updated_at: datetime


class CanvasUpdateIn(BaseModel):
    expected_version: int = Field(ge=1)
    blocks: list[CanvasBlockIn] = Field(max_length=100)


class CanvasLockIn(BaseModel):
    block_id: str | None = Field(default=None, min_length=1, max_length=64)
    ttl_seconds: int = Field(default=30, ge=5, le=300)


class HealthOut(BaseModel):
    status: Literal["ok", "degraded"]
    mongodb: Literal["ok", "error"]
    redis: Literal["ok", "error"]
