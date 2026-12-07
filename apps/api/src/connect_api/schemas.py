from datetime import datetime
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, Field

from connect_api.models import ChannelType, MessageAttachment, WorkspacePlan, WorkspaceRole

T = TypeVar("T")


class WorkspaceOut(BaseModel):
    id: str
    slug: str
    name: str
    plan: WorkspacePlan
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


class WorkspaceMemberOut(BaseModel):
    id: str
    workspace_id: str
    user_id: str
    role: WorkspaceRole
    title: str | None = None
    joined_at: datetime
    user: UserOut | None = None


class ChannelOut(BaseModel):
    id: str
    workspace_id: str
    name: str
    slug: str
    topic: str | None = None
    description: str | None = None
    is_private: bool
    channel_type: ChannelType
    member_ids: list[str]
    created_by: str
    created_at: datetime


class CreateChannelIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    topic: str | None = None
    description: str | None = None
    is_private: bool = False
    member_ids: list[str] = Field(default_factory=list)
    created_by: str = "system"


class MessageOut(BaseModel):
    id: str
    workspace_id: str
    channel_id: str
    author_id: str
    body: str
    thread_root_id: str | None = None
    attachments: list[MessageAttachment] = Field(default_factory=list)
    reactions: dict[str, list[str]] = Field(default_factory=dict)
    edited_at: datetime | None = None
    created_at: datetime


class CreateMessageIn(BaseModel):
    author_id: str
    body: str = Field(min_length=1)
    thread_root_id: str | None = None
    attachments: list[MessageAttachment] = Field(default_factory=list)


class PaginatedOut(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    cursor: str | None = None


class HealthOut(BaseModel):
    status: Literal["ok", "degraded"]
    mongodb: Literal["ok", "error"]
    redis: Literal["ok", "error"]
