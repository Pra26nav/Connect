from datetime import UTC, datetime
from typing import Annotated, Literal

from beanie import Document, Indexed
from pydantic import BaseModel, Field
from pymongo import ASCENDING, IndexModel
from tenant_core import TenantDocument

WorkspaceRole = Literal["owner", "admin", "member", "guest"]
WorkspacePlan = Literal["free", "pro", "enterprise"]
ChannelType = Literal["public", "private", "dm"]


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
    avatar_url: str | None = None
    is_active: bool = True
    created_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "users"


class WorkspaceMember(TenantDocument):
    user_id: Annotated[str, Indexed()]
    role: WorkspaceRole = "member"
    title: str | None = None
    joined_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "workspace_members"
        indexes = [
            IndexModel(
                [("workspace_id", ASCENDING), ("user_id", ASCENDING)],
                unique=True,
                name="uniq_workspace_user",
            )
        ]


class Channel(TenantDocument):
    name: str
    slug: str
    topic: str | None = None
    description: str | None = None
    is_private: bool = False
    channel_type: ChannelType = "public"
    member_ids: list[str] = Field(default_factory=list)
    created_by: str
    created_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "channels"
        indexes = [
            IndexModel(
                [("workspace_id", ASCENDING), ("slug", ASCENDING)],
                unique=True,
                name="uniq_workspace_channel_slug",
            )
        ]


class MessageAttachment(BaseModel):
    key: str
    filename: str
    content_type: str
    size_bytes: int
    url: str | None = None


class Message(TenantDocument):
    channel_id: Annotated[str, Indexed()]
    author_id: Annotated[str, Indexed()]
    body: str
    thread_root_id: str | None = None
    attachments: list[MessageAttachment] = Field(default_factory=list)
    reactions: dict[str, list[str]] = Field(default_factory=dict)
    edited_at: datetime | None = None
    created_at: datetime = Field(default_factory=utc_now)

    class Settings:
        name = "messages"
        indexes = [
            IndexModel(
                [("workspace_id", ASCENDING), ("channel_id", ASCENDING), ("created_at", ASCENDING)],
                name="idx_workspace_channel_created",
            )
        ]


ALL_DOCUMENTS: list[type[Document]] = [
    Workspace,
    User,
    WorkspaceMember,
    Channel,
    Message,
]
