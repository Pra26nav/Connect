import asyncio
import json
import re
import secrets
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from beanie import PydanticObjectId
from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pymongo import DESCENDING
from tenant_core import TenantScopedRepository

from connect_api.config import get_settings
from connect_api.db import clients
from connect_api.deps import (
    AuthContext,
    get_current_auth,
    get_tenant_workspace_id,
    require_permission,
)
from connect_api.models import (
    Channel,
    ChannelMember,
    LastMessageSummary,
    Membership,
    Message,
    User,
    Workspace,
    WorkspaceInvite,
)
from connect_api.schemas import (
    AuthTokenOut,
    ChannelMemberOut,
    ChannelOut,
    CreateChannelIn,
    CreateInviteIn,
    CreateMessageIn,
    CursorPageOut,
    HealthOut,
    InviteOut,
    LoginRequest,
    MarkReadIn,
    MembershipOut,
    MeOut,
    MessageOut,
    RegisterRequest,
    UpdateMessageIn,
    UserOut,
    WorkspaceOut,
)
from connect_api.security import (
    Permission,
    create_access_token,
    generate_refresh_token,
    has_permission,
    hash_password,
    hash_refresh_token,
    verify_password,
)

router = APIRouter()

membership_repo = TenantScopedRepository(Membership)
channel_repo = TenantScopedRepository(Channel)
channel_member_repo = TenantScopedRepository(ChannelMember)
message_repo = TenantScopedRepository(Message)
invite_repo = TenantScopedRepository(WorkspaceInvite)


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "channel"


def _ws_to_out(ws: Workspace) -> WorkspaceOut:
    return WorkspaceOut(
        id=str(ws.id),
        slug=ws.slug,
        name=ws.name,
        plan=ws.plan,
        created_at=ws.created_at,
        updated_at=ws.updated_at,
    )


def _user_to_out(user: User) -> UserOut:
    return UserOut(
        id=str(user.id),
        email=user.email,
        username=user.username,
        display_name=user.display_name,
        avatar_url=user.avatar_url,
        is_active=user.is_active,
        created_at=user.created_at,
    )


def _membership_to_out(m: Membership, user: User | None = None) -> MembershipOut:
    return MembershipOut(
        id=str(m.id),
        workspace_id=m.workspace_id,
        user_id=m.user_id,
        role=m.role,
        title=m.title,
        joined_at=m.joined_at,
        user=_user_to_out(user) if user is not None else None,
    )


def _channel_to_out(
    channel: Channel,
    member: ChannelMember | None = None,
) -> ChannelOut:
    unread_count = (
        max(0, channel.last_seq - member.last_read_seq) if member is not None else 0
    )
    return ChannelOut(
        id=str(channel.id),
        workspace_id=channel.workspace_id,
        name=channel.name,
        slug=channel.slug,
        topic=channel.topic,
        description=channel.description,
        channel_type=channel.channel_type,
        is_private=channel.is_private,
        last_seq=channel.last_seq,
        last_message=channel.last_message,
        dm_participant_ids=channel.dm_participant_ids,
        unread_count=unread_count,
        is_member=member is not None,
        muted=member.muted if member is not None else False,
        created_by=channel.created_by,
        created_at=channel.created_at,
    )


def _channel_member_to_out(cm: ChannelMember) -> ChannelMemberOut:
    return ChannelMemberOut(
        id=str(cm.id),
        workspace_id=cm.workspace_id,
        channel_id=cm.channel_id,
        user_id=cm.user_id,
        last_read_seq=cm.last_read_seq,
        muted=cm.muted,
        joined_at=cm.joined_at,
    )


def _message_to_out(msg: Message) -> MessageOut:
    return MessageOut(
        id=str(msg.id),
        workspace_id=msg.workspace_id,
        channel_id=msg.channel_id,
        seq=msg.seq,
        author_id=msg.author_id,
        text=msg.text,
        thread_root_id=msg.thread_root_id,
        reply_count=msg.reply_count,
        reactions=msg.reactions,
        attachments=msg.attachments,
        schema_version=msg.schema_version,
        edited_at=msg.edited_at,
        created_at=msg.created_at,
    )


async def _issue_session_tokens(
    response: Response,
    *,
    user: User,
    membership: Membership,
) -> AuthTokenOut:
    settings = get_settings()
    access_token, expires_in = create_access_token(
        user_id=str(user.id),
        workspace_id=membership.workspace_id,
        role=membership.role,
        settings=settings,
    )
    raw_refresh = generate_refresh_token()
    if clients.redis_client is not None:
        refresh_key = f"refresh:{hash_refresh_token(raw_refresh)}"
        await clients.redis_client.set(
            refresh_key,
            json.dumps(
                {
                    "user_id": str(user.id),
                    "workspace_id": membership.workspace_id,
                }
            ),
            ex=settings.refresh_token_ttl_seconds,
        )
    response.set_cookie(
        key="refresh_token",
        value=raw_refresh,
        httponly=True,
        samesite="lax",
        secure=settings.app_env == "production",
        path="/api/v1/auth",
        max_age=settings.refresh_token_ttl_seconds,
    )
    return AuthTokenOut(
        access_token=access_token,
        expires_in=expires_in,
        user=_user_to_out(user),
        membership=_membership_to_out(membership, user),
    )


@router.get("/health", response_model=HealthOut, tags=["health"])
async def health_check() -> HealthOut:
    mongo_status = "error"
    redis_status = "error"

    if clients.mongo_client is not None:
        try:
            await clients.mongo_client.admin.command("ping")
            mongo_status = "ok"
        except Exception:
            mongo_status = "error"

    if clients.redis_client is not None:
        try:
            await clients.redis_client.ping()
            redis_status = "ok"
        except Exception:
            redis_status = "error"

    overall = "ok" if mongo_status == "ok" and redis_status == "ok" else "degraded"
    return HealthOut(status=overall, mongodb=mongo_status, redis=redis_status)


# ---------------------------------------------------------------------------
# Auth & Invite Endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/api/v1/auth/register",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    tags=["auth"],
)
async def register_user(request: Request, payload: RegisterRequest) -> UserOut:
    email = payload.email.strip().lower()
    username = payload.username.strip().lower()
    if await User.find_one(User.email == email) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )
    if await User.find_one(User.username == username) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username already taken",
        )

    user = User(
        email=email,
        username=username,
        display_name=payload.display_name.strip(),
        password_hash=hash_password(payload.password),
    )
    await user.insert()

    workspace_id = getattr(request.state, "workspace_id", None)
    if payload.invite_code and workspace_id:
        await _consume_invite(workspace_id, payload.invite_code, str(user.id))

    return _user_to_out(user)


@router.post("/api/v1/auth/login", response_model=AuthTokenOut, tags=["auth"])
async def login(
    payload: LoginRequest,
    response: Response,
    workspace_id: str = Depends(get_tenant_workspace_id),
) -> AuthTokenOut:
    email = payload.email.strip().lower()
    user = await User.find_one(User.email == email)
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is disabled",
        )

    membership = await membership_repo.find_one(workspace_id, {"user_id": str(user.id)})
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User does not belong to this workspace",
        )

    return await _issue_session_tokens(response, user=user, membership=membership)


@router.post("/api/v1/auth/refresh", response_model=AuthTokenOut, tags=["auth"])
async def refresh_session(
    response: Response,
    workspace_id: str = Depends(get_tenant_workspace_id),
    refresh_token: str | None = Cookie(default=None),
) -> AuthTokenOut:
    if not refresh_token or clients.redis_client is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing refresh token",
        )

    refresh_key = f"refresh:{hash_refresh_token(refresh_token)}"
    raw_session = await clients.redis_client.get(refresh_key)
    if raw_session is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
        )

    await clients.redis_client.delete(refresh_key)
    session_data = json.loads(raw_session)
    if session_data.get("workspace_id") != workspace_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Refresh token does not match resolved workspace",
        )

    user = await User.get(PydanticObjectId(session_data["user_id"]))
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")

    membership = await membership_repo.find_one(workspace_id, {"user_id": str(user.id)})
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User membership no longer exists",
        )

    return await _issue_session_tokens(response, user=user, membership=membership)


@router.post("/api/v1/auth/logout", status_code=status.HTTP_204_NO_CONTENT, tags=["auth"])
async def logout(
    response: Response,
    refresh_token: str | None = Cookie(default=None),
) -> None:
    if refresh_token and clients.redis_client is not None:
        await clients.redis_client.delete(f"refresh:{hash_refresh_token(refresh_token)}")
    response.delete_cookie(key="refresh_token", path="/api/v1/auth")


@router.get("/api/v1/auth/me", response_model=MeOut, tags=["auth"])
async def get_me(auth: AuthContext = Depends(get_current_auth)) -> MeOut:
    user = await User.get(PydanticObjectId(auth.user_id))
    membership = await membership_repo.find_one(auth.workspace_id, {"user_id": auth.user_id})
    if user is None or membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")
    return MeOut(
        user=_user_to_out(user),
        membership=_membership_to_out(membership, user),
        permissions=sorted(str(p) for p in auth.permissions),
    )


async def _consume_invite(workspace_id: str, code: str, user_id: str) -> Membership:
    invite = await invite_repo.find_one(workspace_id, {"code": code, "revoked": False})
    if invite is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invite not found")
    if invite.expires_at.replace(tzinfo=UTC) < datetime.now(UTC):
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Invite expired")
    if invite.max_uses is not None and invite.uses >= invite.max_uses:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Invite usage limit reached",
        )

    existing = await membership_repo.find_one(workspace_id, {"user_id": user_id})
    if existing is not None:
        return existing

    membership = await membership_repo.insert(
        workspace_id,
        Membership(workspace_id=workspace_id, user_id=user_id, role=invite.role),
    )
    await invite_repo.update_by_id(workspace_id, invite.id, {"$inc": {"uses": 1}})
    return membership


@router.post(
    "/api/v1/invites",
    response_model=InviteOut,
    status_code=status.HTTP_201_CREATED,
    tags=["invites"],
)
async def create_invite(
    payload: CreateInviteIn,
    auth: AuthContext = Depends(require_permission(Permission.MEMBER_INVITE)),
) -> InviteOut:
    code = secrets.token_urlsafe(16)
    invite = await invite_repo.insert(
        auth.workspace_id,
        WorkspaceInvite(
            workspace_id=auth.workspace_id,
            code=code,
            role=payload.role,
            created_by=auth.user_id,
            expires_at=datetime.now(UTC) + timedelta(hours=payload.expires_in_hours),
            max_uses=payload.max_uses,
        ),
    )
    return InviteOut(
        id=str(invite.id),
        workspace_id=invite.workspace_id,
        code=invite.code,
        invite_path=f"/invite/{invite.code}",
        role=invite.role,
        expires_at=invite.expires_at,
        max_uses=invite.max_uses,
        uses=invite.uses,
        revoked=invite.revoked,
        created_at=invite.created_at,
    )


@router.post("/api/v1/invites/{code}/accept", response_model=MembershipOut, tags=["invites"])
async def accept_invite(
    code: str,
    user_id: str = Query(..., description="Authenticated or registering user ID"),
    workspace_id: str = Depends(get_tenant_workspace_id),
) -> MembershipOut:
    user = await User.get(PydanticObjectId(user_id))
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    membership = await _consume_invite(workspace_id, code, str(user.id))
    return _membership_to_out(membership, user)


# ---------------------------------------------------------------------------
# Workspace & Member Endpoints
# ---------------------------------------------------------------------------


@router.get("/api/v1/workspaces", response_model=list[WorkspaceOut], tags=["workspaces"])
async def list_workspaces() -> list[WorkspaceOut]:
    workspaces = await Workspace.find_all().sort("name").to_list()
    return [_ws_to_out(ws) for ws in workspaces]


@router.get("/api/v1/workspaces/{slug}", response_model=WorkspaceOut, tags=["workspaces"])
async def get_workspace(slug: str) -> WorkspaceOut:
    ws = await Workspace.find_one(Workspace.slug == slug)
    if ws is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    return _ws_to_out(ws)


@router.get("/api/v1/members", response_model=list[MembershipOut], tags=["members"])
async def list_members(auth: AuthContext = Depends(get_current_auth)) -> list[MembershipOut]:
    members = await membership_repo.find_many(auth.workspace_id)
    user_oids = []
    for member in members:
        with suppress(Exception):
            user_oids.append(PydanticObjectId(member.user_id))
    users = await User.find({"_id": {"$in": user_oids}}).to_list() if user_oids else []
    users_by_id = {str(u.id): u for u in users}
    return [_membership_to_out(m, users_by_id.get(m.user_id)) for m in members]


# ---------------------------------------------------------------------------
# Channels & O(1) Unread Counts
# ---------------------------------------------------------------------------


@router.get("/api/v1/channels", response_model=list[ChannelOut], tags=["channels"])
async def list_channels(auth: AuthContext = Depends(get_current_auth)) -> list[ChannelOut]:
    memberships = await channel_member_repo.find_many(
        auth.workspace_id,
        {"user_id": auth.user_id},
    )
    member_by_channel = {cm.channel_id: cm for cm in memberships}
    joined_oids: list[PydanticObjectId] = []
    for ch_id in member_by_channel:
        with suppress(Exception):
            joined_oids.append(PydanticObjectId(ch_id))

    if auth.role == "guest":
        # Guests only see channels they explicitly belong to
        channels = (
            await channel_repo.find_many(
                auth.workspace_id,
                {"_id": {"$in": joined_oids}},
                sort="name",
            )
            if joined_oids
            else []
        )
    else:
        channels = await channel_repo.find_many(
            auth.workspace_id,
            {
                "$or": [
                    {"channel_type": "public"},
                    {"_id": {"$in": joined_oids}},
                ]
            },
            sort="name",
        )

    return [_channel_to_out(ch, member_by_channel.get(str(ch.id))) for ch in channels]


@router.post(
    "/api/v1/channels",
    response_model=ChannelOut,
    status_code=status.HTTP_201_CREATED,
    tags=["channels"],
)
async def create_channel(
    payload: CreateChannelIn,
    auth: AuthContext = Depends(get_current_auth),
) -> ChannelOut:
    required_perm = (
        Permission.CHANNEL_CREATE_PRIVATE
        if payload.channel_type in {"private", "dm", "group_dm"}
        else Permission.CHANNEL_CREATE_PUBLIC
    )
    if not has_permission(auth.role, required_perm):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Missing required permission: {required_perm}",
        )

    slug = _slugify(payload.name)
    existing = await channel_repo.find_one(auth.workspace_id, {"slug": slug})
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Channel '{slug}' already exists in workspace",
        )

    is_private = payload.channel_type != "public"
    participants = sorted({auth.user_id, *payload.dm_participant_ids}) if is_private else []

    channel = await channel_repo.insert(
        auth.workspace_id,
        Channel(
            workspace_id=auth.workspace_id,
            name=payload.name.strip(),
            slug=slug,
            topic=payload.topic,
            description=payload.description,
            channel_type=payload.channel_type,
            is_private=is_private,
            dm_participant_ids=participants,
            created_by=auth.user_id,
        ),
    )

    creator_member = await channel_member_repo.insert(
        auth.workspace_id,
        ChannelMember(
            workspace_id=auth.workspace_id,
            channel_id=str(channel.id),
            user_id=auth.user_id,
            last_read_seq=0,
        ),
    )

    for participant_id in payload.dm_participant_ids:
        if participant_id != auth.user_id:
            await channel_member_repo.insert(
                auth.workspace_id,
                ChannelMember(
                    workspace_id=auth.workspace_id,
                    channel_id=str(channel.id),
                    user_id=participant_id,
                    last_read_seq=0,
                ),
            )

    return _channel_to_out(channel, creator_member)


@router.post(
    "/api/v1/channels/{channel_id}/join",
    response_model=ChannelMemberOut,
    tags=["channels"],
)
async def join_channel(
    channel_id: str,
    auth: AuthContext = Depends(require_permission(Permission.CHANNEL_JOIN_PUBLIC)),
) -> ChannelMemberOut:
    channel = await channel_repo.get_by_id(auth.workspace_id, channel_id)
    if channel is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found")

    if channel.channel_type != "public" or channel.is_private:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot self-join a private or direct message channel",
        )

    existing = await channel_member_repo.find_one(
        auth.workspace_id,
        {"channel_id": channel_id, "user_id": auth.user_id},
    )
    if existing is not None:
        return _channel_member_to_out(existing)

    cm = await channel_member_repo.insert(
        auth.workspace_id,
        ChannelMember(
            workspace_id=auth.workspace_id,
            channel_id=channel_id,
            user_id=auth.user_id,
            last_read_seq=0,
        ),
    )
    return _channel_member_to_out(cm)


@router.post(
    "/api/v1/channels/{channel_id}/read",
    response_model=ChannelMemberOut,
    tags=["channels"],
)
async def mark_channel_read(
    channel_id: str,
    payload: MarkReadIn,
    auth: AuthContext = Depends(get_current_auth),
) -> ChannelMemberOut:
    channel = await channel_repo.get_by_id(auth.workspace_id, channel_id)
    if channel is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found")

    target_seq = payload.last_read_seq if payload.last_read_seq is not None else channel.last_seq
    target_seq = min(target_seq, channel.last_seq)

    updated = await channel_member_repo.update_one(
        auth.workspace_id,
        {"channel_id": channel_id, "user_id": auth.user_id},
        {"$set": {"last_read_seq": target_seq}},
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Join the channel before marking messages read",
        )
    return _channel_member_to_out(updated)


# ---------------------------------------------------------------------------
# Messages & _id Cursor Pagination (no skip())
# ---------------------------------------------------------------------------


async def _assert_channel_access(auth: AuthContext, channel_id: str) -> Channel:
    channel = await channel_repo.get_by_id(auth.workspace_id, channel_id)
    if channel is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found")

    if channel.channel_type != "public" or channel.is_private or auth.role == "guest":
        membership = await channel_member_repo.find_one(
            auth.workspace_id,
            {"channel_id": channel_id, "user_id": auth.user_id},
        )
        if membership is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have access to this channel",
            )
    return channel


@router.get(
    "/api/v1/channels/{channel_id}/messages",
    response_model=CursorPageOut,
    tags=["messages"],
)
async def list_messages(
    channel_id: str,
    before_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    thread_root_id: str | None = Query(default=None),
    auth: AuthContext = Depends(get_current_auth),
) -> CursorPageOut:
    await _assert_channel_access(auth, channel_id)

    query: dict[str, object] = {"channel_id": channel_id}
    if thread_root_id is not None:
        query["thread_root_id"] = thread_root_id

    if before_id is not None:
        try:
            before_oid = PydanticObjectId(before_id)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid before_id cursor",
            ) from exc
        query["_id"] = {"$lt": before_oid}

    rows = await message_repo.find_many(
        auth.workspace_id,
        query,
        sort=[("_id", DESCENDING)],
        limit=limit + 1,
    )
    has_more = len(rows) > limit
    page_items = rows[:limit]
    next_cursor = str(page_items[-1].id) if has_more and page_items else None

    return CursorPageOut(
        items=[_message_to_out(m) for m in page_items],
        has_more=has_more,
        next_cursor=next_cursor,
    )


@router.post(
    "/api/v1/channels/{channel_id}/messages",
    response_model=MessageOut,
    status_code=status.HTTP_201_CREATED,
    tags=["messages"],
)
async def create_message(
    channel_id: str,
    payload: CreateMessageIn,
    auth: AuthContext = Depends(require_permission(Permission.MESSAGE_SEND)),
) -> MessageOut:
    await _assert_channel_access(auth, channel_id)

    updated_channel = await channel_repo.update_by_id(
        auth.workspace_id,
        channel_id,
        {"$inc": {"last_seq": 1}},
    )
    if updated_channel is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found")

    seq = updated_channel.last_seq
    message = await message_repo.insert(
        auth.workspace_id,
        Message(
            workspace_id=auth.workspace_id,
            channel_id=channel_id,
            seq=seq,
            author_id=auth.user_id,
            text=payload.text,
            thread_root_id=payload.thread_root_id,
            attachments=payload.attachments,
        ),
    )

    if payload.thread_root_id:
        await message_repo.update_by_id(
            auth.workspace_id,
            payload.thread_root_id,
            {"$inc": {"reply_count": 1}},
        )
    else:
        summary = LastMessageSummary(
            message_id=str(message.id),
            seq=seq,
            author_id=auth.user_id,
            text=message.text,
            created_at=message.created_at,
        )
        await channel_repo.update_by_id(
            auth.workspace_id,
            channel_id,
            {"$set": {"last_message": summary.model_dump(mode="json")}},
        )

    await channel_member_repo.update_one(
        auth.workspace_id,
        {"channel_id": channel_id, "user_id": auth.user_id},
        {"$set": {"last_read_seq": seq}},
    )

    out = _message_to_out(message)

    if clients.redis_client is not None:
        event = {
            "type": "message.created",
            "workspace_id": auth.workspace_id,
            "message": out.model_dump(mode="json"),
        }
        await clients.redis_client.publish(f"ws:workspace:{auth.workspace_id}", json.dumps(event))

    if clients.arq_pool is not None:
        await clients.arq_pool.enqueue_job(
            "index_message_in_search",
            auth.workspace_id,
            str(message.id),
        )

    return out


@router.patch(
    "/api/v1/channels/{channel_id}/messages/{message_id}",
    response_model=MessageOut,
    tags=["messages"],
)
async def update_message(
    channel_id: str,
    message_id: str,
    payload: UpdateMessageIn,
    auth: AuthContext = Depends(require_permission(Permission.MESSAGE_EDIT_OWN)),
) -> MessageOut:
    existing = await message_repo.find_one(
        auth.workspace_id,
        {"_id": PydanticObjectId(message_id), "channel_id": channel_id},
    )
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")
    if existing.author_id != auth.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only edit your own messages",
        )

    updated = await message_repo.update_by_id(
        auth.workspace_id,
        message_id,
        {"$set": {"text": payload.text, "edited_at": datetime.now(UTC)}},
    )
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")
    return _message_to_out(updated)


@router.delete(
    "/api/v1/channels/{channel_id}/messages/{message_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["messages"],
)
async def delete_message(
    channel_id: str,
    message_id: str,
    auth: AuthContext = Depends(get_current_auth),
) -> None:
    existing = await message_repo.find_one(
        auth.workspace_id,
        {"_id": PydanticObjectId(message_id), "channel_id": channel_id},
    )
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")

    if existing.author_id != auth.user_id and not has_permission(
        auth.role, Permission.MESSAGE_DELETE_ANY
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions to delete this message",
        )

    await message_repo.delete_by_id(auth.workspace_id, message_id)


# ---------------------------------------------------------------------------
# WebSocket
# ---------------------------------------------------------------------------


@router.websocket("/ws")
async def workspace_websocket(websocket: WebSocket) -> None:
    workspace_id = getattr(websocket.state, "workspace_id", None)
    if not workspace_id:
        await websocket.close(code=4400)
        return

    await websocket.accept()
    connection_id = str(uuid4())
    await websocket.send_json(
        {
            "type": "ws.ready",
            "workspace_id": workspace_id,
            "connection_id": connection_id,
        }
    )

    pubsub = None
    listener_task: asyncio.Task[None] | None = None

    if clients.redis_client is not None:
        pubsub = clients.redis_client.pubsub()
        await pubsub.subscribe(f"ws:workspace:{workspace_id}")

        async def _forward_pubsub() -> None:
            assert pubsub is not None
            async for raw_msg in pubsub.listen():
                if raw_msg.get("type") == "message":
                    data = raw_msg.get("data")
                    if isinstance(data, str):
                        await websocket.send_text(data)

        listener_task = asyncio.create_task(_forward_pubsub())

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                frame = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_json({"type": "ws.error", "message": "Invalid JSON frame"})
                continue

            frame_type = frame.get("type")
            if frame_type == "ws.ping":
                await websocket.send_json(
                    {
                        "type": "ws.pong",
                        "timestamp": datetime.now(UTC).isoformat(),
                    }
                )
            elif (
                frame_type in {"typing.start", "typing.stop", "presence.update"}
                and clients.redis_client is not None
            ):
                frame["workspace_id"] = workspace_id
                await clients.redis_client.publish(
                    f"ws:workspace:{workspace_id}",
                    json.dumps(frame),
                )
    except WebSocketDisconnect:
        pass
    finally:
        if listener_task is not None:
            listener_task.cancel()
            with suppress(asyncio.CancelledError):
                await listener_task
        if pubsub is not None:
            await pubsub.unsubscribe(f"ws:workspace:{workspace_id}")
            await pubsub.aclose()
