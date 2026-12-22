import json
import re
import secrets
from contextlib import suppress
from datetime import UTC, datetime, timedelta

from beanie import PydanticObjectId
from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import ValidationError
from pymongo import ASCENDING, DESCENDING
from tenant_core import TenantScopedRepository

from connect_api.ai import stream_ask_workspace_sse, stream_catch_me_up_sse
from connect_api.analytics import get_admin_analytics, record_workspace_activity
from connect_api.audit import record_audit_event
from connect_api.canvas import (
    CanvasConflictError,
    acquire_canvas_lock,
    get_channel_canvas,
    release_canvas_lock,
    update_channel_canvas,
)
from connect_api.config import get_settings
from connect_api.db import clients
from connect_api.deps import (
    AuthContext,
    get_current_auth,
    get_tenant_workspace_id,
    require_permission,
)
from connect_api.integrations import (
    execute_slash_command,
    generate_api_key,
    generate_webhook_secret,
    hash_api_key,
    scheduled_to_out,
    verify_webhook_signature,
    vote_on_poll,
)
from connect_api.models import (
    AuditEvent,
    Channel,
    ChannelMember,
    IncomingWebhook,
    Membership,
    Message,
    MessageDraft,
    Notification,
    ScheduledMessage,
    User,
    Workspace,
    WorkspaceApiKey,
    WorkspaceInvite,
    WorkspaceTheme,
)
from connect_api.ratelimit import consume_token_bucket, rate_limit
from connect_api.schemas import (
    AdminAnalyticsOut,
    ApiKeyMessageIn,
    ApiKeyOut,
    AskWorkspaceIn,
    AuditEventOut,
    AuthTokenOut,
    CanvasLockIn,
    CanvasOut,
    CanvasUpdateIn,
    ChannelMemberOut,
    ChannelOut,
    CreateApiKeyIn,
    CreateChannelIn,
    CreateInviteIn,
    CreateMessageIn,
    CreateWebhookIn,
    CursorPageOut,
    DemoLoginRequest,
    DraftOut,
    DraftUpsertIn,
    HealthOut,
    HuddleConfigOut,
    HuddleIceServerOut,
    InviteOut,
    LoginRequest,
    MarkReadIn,
    MembershipOut,
    MeOut,
    MessageOut,
    MuteChannelIn,
    NotificationOut,
    PollOut,
    PollVoteIn,
    PresenceOut,
    PresignUploadIn,
    PresignUploadOut,
    ReactionToggleOut,
    RegisterRequest,
    ScheduledMessageIn,
    ScheduledMessageOut,
    SearchOut,
    SlashCommandIn,
    SlashCommandOut,
    ToggleReactionIn,
    UpdateMessageIn,
    UserOut,
    WebhookIngestIn,
    WebhookOut,
    WorkspaceOut,
    WorkspaceThemeUpdateIn,
)
from connect_api.search import get_accessible_channels, search_workspace_messages
from connect_api.security import (
    Permission,
    create_access_token,
    generate_refresh_token,
    has_permission,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from connect_api.uploads import create_presigned_upload
from connect_api.ws import (
    message_to_out,
    room_manager,
    send_channel_message,
)
from connect_api.ws.gateway import presence_redis_key
from connect_api.ws.messages import toggle_message_reaction

router = APIRouter()

membership_repo = TenantScopedRepository(Membership)
channel_repo = TenantScopedRepository(Channel)
channel_member_repo = TenantScopedRepository(ChannelMember)
message_repo = TenantScopedRepository(Message)
invite_repo = TenantScopedRepository(WorkspaceInvite)
notification_repo = TenantScopedRepository(Notification)
audit_repo = TenantScopedRepository(AuditEvent)
scheduled_repo = TenantScopedRepository(ScheduledMessage)
draft_repo = TenantScopedRepository(MessageDraft)
webhook_repo = TenantScopedRepository(IncomingWebhook)
api_key_repo = TenantScopedRepository(WorkspaceApiKey)
_bot_bearer_scheme = HTTPBearer(auto_error=False)


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "channel"


def _ws_to_out(ws: Workspace) -> WorkspaceOut:
    return WorkspaceOut(
        id=str(ws.id),
        slug=ws.slug,
        name=ws.name,
        plan=ws.plan,
        theme=ws.theme,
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
        last_read_seq=member.last_read_seq if member is not None else 0,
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
    return message_to_out(msg)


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
        path="/api",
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
    "/api/auth/register",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    tags=["auth"],
)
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


@router.post("/api/auth/login", response_model=AuthTokenOut, tags=["auth"])
@router.post("/api/v1/auth/login", response_model=AuthTokenOut, tags=["auth"])
async def login(
    request: Request,
    payload: LoginRequest,
    response: Response,
    workspace_id: str = Depends(get_tenant_workspace_id),
) -> AuthTokenOut:
    email = payload.email.strip().lower()
    user = await User.find_one(User.email == email)
    ip_addr = request.client.host if request.client else None
    if user is None or not verify_password(payload.password, user.password_hash):
        await record_audit_event(
            workspace_id=workspace_id,
            actor_id=str(user.id) if user is not None else "anonymous",
            action="auth.login_failed",
            target_type="user",
            target_id=str(user.id) if user is not None else None,
            ip_address=ip_addr,
            details={"email": email},
        )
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

    await record_audit_event(
        workspace_id=workspace_id,
        actor_id=str(user.id),
        action="auth.login",
        target_type="user",
        target_id=str(user.id),
        ip_address=ip_addr,
        details={"role": membership.role},
    )
    return await _issue_session_tokens(response, user=user, membership=membership)


@router.post("/api/auth/demo-login", response_model=AuthTokenOut, tags=["auth"])
@router.post("/api/v1/auth/demo-login", response_model=AuthTokenOut, tags=["auth"])
async def demo_login(
    request: Request,
    response: Response,
    payload: DemoLoginRequest,
) -> AuthTokenOut:
    """One-click demo login for local/dev environments setting refresh cookie & scoped JWT."""
    settings = get_settings()
    if settings.app_env.lower() not in {"development", "dev", "local", "test"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo login is disabled outside development/test environments",
        )

    header_ws_id = getattr(request.state, "workspace_id", None)
    header_slug = getattr(request.state, "workspace_slug", None)
    target_slug = (payload.workspace_slug or header_slug or "acme").strip().lower()

    if header_slug and payload.workspace_slug and header_slug != target_slug:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace slug mismatch with resolved tenant",
        )

    ws = await Workspace.find_one(Workspace.slug == target_slug)
    if ws is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workspace '{target_slug}' not found",
        )
    workspace_id = str(header_ws_id or ws.id)

    user: User | None = None
    membership: Membership | None = None

    if payload.email:
        email = payload.email.strip().lower()
        user = await User.find_one(User.email == email)
        if user is not None:
            membership = await membership_repo.find_one(workspace_id, {"user_id": str(user.id)})
    else:
        role = payload.role or "owner"
        membership = await membership_repo.find_one(workspace_id, {"role": role})
        if membership is not None:
            with suppress(Exception):
                user = await User.get(PydanticObjectId(membership.user_id))

    if user is None or membership is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Matching seeded demo user not found in workspace",
        )

    await record_audit_event(
        workspace_id=workspace_id,
        actor_id=str(user.id),
        action="auth.demo_login",
        target_type="user",
        target_id=str(user.id),
        ip_address=request.client.host if request.client else None,
        details={"role": membership.role, "workspace_slug": target_slug},
    )
    return await _issue_session_tokens(response, user=user, membership=membership)


@router.post("/api/auth/refresh", response_model=AuthTokenOut, tags=["auth"])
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


@router.post("/api/auth/logout", status_code=status.HTTP_204_NO_CONTENT, tags=["auth"])
@router.post("/api/v1/auth/logout", status_code=status.HTTP_204_NO_CONTENT, tags=["auth"])
async def logout(
    response: Response,
    refresh_token: str | None = Cookie(default=None),
) -> None:
    if refresh_token and clients.redis_client is not None:
        await clients.redis_client.delete(f"refresh:{hash_refresh_token(refresh_token)}")
    response.delete_cookie(key="refresh_token", path="/api")


@router.get("/api/auth/me", response_model=MeOut, tags=["auth"])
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
    "/api/invites",
    response_model=InviteOut,
    status_code=status.HTTP_201_CREATED,
    tags=["invites"],
)
@router.post(
    "/api/v1/invites",
    response_model=InviteOut,
    status_code=status.HTTP_201_CREATED,
    tags=["invites"],
)
async def create_invite(
    request: Request,
    payload: CreateInviteIn,
    auth: AuthContext = Depends(require_permission(Permission.MEMBER_INVITE)),
    _rl: AuthContext = Depends(rate_limit("invites", capacity=10, refill_per_second=0.2)),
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
    await record_audit_event(
        workspace_id=auth.workspace_id,
        actor_id=auth.user_id,
        action="invite.created",
        target_type="workspace_invite",
        target_id=str(invite.id),
        ip_address=request.client.host if request.client else None,
        details={"role": payload.role},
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


@router.post("/api/invites/{code}/accept", response_model=MembershipOut, tags=["invites"])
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


@router.get("/api/workspaces", response_model=list[WorkspaceOut], tags=["workspaces"])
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


@router.get("/api/members", response_model=list[MembershipOut], tags=["members"])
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


@router.get("/api/channels", response_model=list[ChannelOut], tags=["channels"])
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
    request: Request,
    payload: CreateChannelIn,
    auth: AuthContext = Depends(rate_limit("channels", capacity=10, refill_per_second=0.5)),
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

    await record_audit_event(
        workspace_id=auth.workspace_id,
        actor_id=auth.user_id,
        action="channel.created",
        target_type="channel",
        target_id=str(channel.id),
        ip_address=request.client.host if request.client else None,
        details={"slug": slug, "channel_type": payload.channel_type},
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
    await record_workspace_activity(
        workspace_id=auth.workspace_id,
        actor_id=auth.user_id,
        event_type="channel.joined",
        channel_id=channel_id,
    )
    return _channel_member_to_out(cm)


@router.post(
    "/api/channels/{channel_id}/read",
    response_model=ChannelMemberOut,
    tags=["channels"],
)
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


@router.patch(
    "/api/v1/channels/{channel_id}/mute",
    response_model=ChannelMemberOut,
    tags=["channels"],
)
async def mute_channel(
    channel_id: str,
    payload: MuteChannelIn,
    auth: AuthContext = Depends(get_current_auth),
) -> ChannelMemberOut:
    channel = await channel_repo.get_by_id(auth.workspace_id, channel_id)
    if channel is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found")

    updated = await channel_member_repo.update_one(
        auth.workspace_id,
        {"channel_id": channel_id, "user_id": auth.user_id},
        {"$set": {"muted": payload.muted}},
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Join the channel before updating mute settings",
        )
    return _channel_member_to_out(updated)


@router.get("/api/v1/notifications", response_model=list[NotificationOut], tags=["notifications"])
async def list_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=100),
    auth: AuthContext = Depends(get_current_auth),
) -> list[NotificationOut]:
    query: dict[str, object] = {"user_id": auth.user_id}
    if unread_only:
        query["read_at"] = None
    items = await notification_repo.find_many(
        auth.workspace_id,
        query,
        sort=[("created_at", DESCENDING)],
        limit=limit,
    )
    return [
        NotificationOut(
            id=str(n.id),
            workspace_id=n.workspace_id,
            user_id=n.user_id,
            channel_id=n.channel_id,
            message_id=n.message_id,
            author_id=n.author_id,
            kind=n.kind,
            text_preview=n.text_preview,
            read_at=n.read_at,
            digest_sent_at=n.digest_sent_at,
            created_at=n.created_at,
        )
        for n in items
    ]


@router.post(
    "/api/v1/notifications/read",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["notifications"],
)
async def mark_notifications_read(auth: AuthContext = Depends(get_current_auth)) -> None:
    collection = Notification.get_pymongo_collection()
    await collection.update_many(
        {"workspace_id": auth.workspace_id, "user_id": auth.user_id, "read_at": None},
        {"$set": {"read_at": datetime.now(UTC)}},
    )


@router.post(
    "/api/v1/uploads/presign",
    response_model=PresignUploadOut,
    tags=["uploads"],
)
async def presign_upload(
    request: Request,
    payload: PresignUploadIn,
    auth: AuthContext = Depends(rate_limit("uploads", capacity=20, refill_per_second=0.5)),
) -> PresignUploadOut:
    try:
        presigned = create_presigned_upload(
            workspace_id=auth.workspace_id,
            filename=payload.filename,
            content_type=payload.content_type,
            size_bytes=payload.size_bytes,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    await record_audit_event(
        workspace_id=auth.workspace_id,
        actor_id=auth.user_id,
        action="upload.presigned",
        target_type="upload",
        target_id=presigned.key,
        ip_address=request.client.host if request.client else None,
        details={"content_type": presigned.content_type, "size_bytes": presigned.size_bytes},
    )
    await record_workspace_activity(
        workspace_id=auth.workspace_id,
        actor_id=auth.user_id,
        event_type="upload.presigned",
        channel_id=payload.channel_id,
    )
    return presigned


def _theme_cache_key(workspace_id: str) -> str:
    return f"workspace:theme:{workspace_id}"


@router.get("/api/workspace/theme", response_model=WorkspaceTheme, tags=["theming"])
async def get_workspace_theme(
    auth: AuthContext = Depends(get_current_auth),
) -> WorkspaceTheme:
    cache_key = _theme_cache_key(auth.workspace_id)
    if clients.redis_client is not None:
        cached = await clients.redis_client.get(cache_key)
        if cached is not None:
            return WorkspaceTheme.model_validate_json(cached)

    ws = await Workspace.get(PydanticObjectId(auth.workspace_id))
    if ws is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")

    if clients.redis_client is not None:
        await clients.redis_client.set(cache_key, ws.theme.model_dump_json(), ex=300)
    return ws.theme


@router.patch("/api/workspace/theme", response_model=WorkspaceTheme, tags=["theming"])
async def update_workspace_theme(
    request: Request,
    payload: WorkspaceThemeUpdateIn,
    auth: AuthContext = Depends(require_permission(Permission.WORKSPACE_MANAGE)),
) -> WorkspaceTheme:
    ws = await Workspace.get(PydanticObjectId(auth.workspace_id))
    if ws is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")

    new_theme = WorkspaceTheme(**payload.model_dump())
    ws.theme = new_theme
    ws.updated_at = datetime.now(UTC)
    await ws.save()

    if clients.redis_client is not None:
        await clients.redis_client.set(
            _theme_cache_key(auth.workspace_id),
            new_theme.model_dump_json(),
            ex=300,
        )

    await record_audit_event(
        workspace_id=auth.workspace_id,
        actor_id=auth.user_id,
        action="workspace.theme_updated",
        target_type="workspace",
        target_id=auth.workspace_id,
        ip_address=request.client.host if request.client else None,
        details=new_theme.model_dump(exclude_none=True),
    )

    await room_manager.publish_presence(
        auth.workspace_id,
        {
            "type": "workspace.theme_updated",
            "workspace_id": auth.workspace_id,
            "theme": new_theme.model_dump(mode="json"),
        },
    )
    return new_theme


@router.get("/api/admin/analytics", response_model=AdminAnalyticsOut, tags=["analytics"])
async def admin_analytics(
    days: int = Query(default=14, ge=1, le=90),
    auth: AuthContext = Depends(require_permission(Permission.WORKSPACE_MANAGE)),
) -> AdminAnalyticsOut:
    return await get_admin_analytics(workspace_id=auth.workspace_id, days=days)


@router.get("/api/v1/audit-events", response_model=list[AuditEventOut], tags=["audit"])
async def list_audit_events(
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(require_permission(Permission.WORKSPACE_MANAGE)),
) -> list[AuditEventOut]:
    events = await audit_repo.find_many(
        auth.workspace_id,
        sort=[("occurred_at", DESCENDING)],
        limit=limit,
    )
    return [
        AuditEventOut(
            id=str(e.id),
            workspace_id=e.workspace_id,
            occurred_at=e.occurred_at,
            actor_id=e.actor_id,
            action=e.action,
            target_type=e.target_type,
            target_id=e.target_id,
            ip_address=e.ip_address,
            details=e.details,
        )
        for e in events
    ]


@router.get("/api/search", response_model=SearchOut, tags=["search"])
async def search_messages_endpoint(
    q: str = Query(default="", max_length=300),
    limit: int = Query(default=20, ge=1, le=50),
    auth: AuthContext = Depends(rate_limit("search", capacity=30, refill_per_second=1.0)),
) -> SearchOut:
    try:
        return await search_workspace_messages(auth=auth, raw_query=q, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/api/channels/{channel_id}/catch-me-up", tags=["ai"])
async def catch_me_up_channel(
    channel_id: str,
    auth: AuthContext = Depends(rate_limit("ai_catchup", capacity=15, refill_per_second=0.25)),
) -> StreamingResponse:
    channel = await _assert_channel_access(auth, channel_id)
    cm = await channel_member_repo.find_one(
        auth.workspace_id,
        {"channel_id": channel_id, "user_id": auth.user_id},
    )
    last_read_seq = cm.last_read_seq if cm is not None else 0

    return StreamingResponse(
        stream_catch_me_up_sse(
            workspace_id=auth.workspace_id,
            channel=channel,
            last_read_seq=last_read_seq,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/api/workspace/ask", tags=["ai"])
async def ask_workspace(
    payload: AskWorkspaceIn,
    auth: AuthContext = Depends(rate_limit("ai_ask", capacity=15, refill_per_second=0.25)),
) -> StreamingResponse:
    allowed_channels = await get_accessible_channels(auth)
    return StreamingResponse(
        stream_ask_workspace_sse(
            workspace_id=auth.workspace_id,
            query=payload.query,
            allowed_channels=allowed_channels,
            top_k=payload.top_k,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/api/v1/presence", response_model=PresenceOut, tags=["presence"])
async def get_workspace_presence(
    auth: AuthContext = Depends(get_current_auth),
) -> PresenceOut:
    """Read workspace member presence statuses purely from Redis (never MongoDB)."""
    members = await membership_repo.find_many(auth.workspace_id)
    user_ids = [m.user_id for m in members]
    if not user_ids or clients.redis_client is None:
        return PresenceOut(statuses={uid: "offline" for uid in user_ids})

    keys = [presence_redis_key(auth.workspace_id, uid) for uid in user_ids]
    values = await clients.redis_client.mget(keys)
    statuses: dict[str, str] = {}
    for uid, val in zip(user_ids, values, strict=False):
        statuses[uid] = val if val in {"online", "away", "offline"} else "offline"
    return PresenceOut(statuses=statuses)  # type: ignore[arg-type]


@router.get(
    "/api/channels/{channel_id}/messages",
    response_model=CursorPageOut,
    tags=["messages"],
)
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
    include_threads: bool = Query(default=False),
    auth: AuthContext = Depends(get_current_auth),
) -> CursorPageOut:
    await _assert_channel_access(auth, channel_id)

    query: dict[str, object] = {"channel_id": channel_id}
    if thread_root_id is not None:
        query["thread_root_id"] = thread_root_id
    elif not include_threads:
        query["thread_root_id"] = None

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
    "/api/channels/{channel_id}/messages",
    response_model=MessageOut,
    status_code=status.HTTP_201_CREATED,
    tags=["messages"],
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
    _rl: AuthContext = Depends(rate_limit("messages", capacity=30, refill_per_second=2.0)),
) -> MessageOut:
    await _assert_channel_access(auth, channel_id)
    try:
        out, _ = await send_channel_message(
            workspace_id=auth.workspace_id,
            channel_id=channel_id,
            author_id=auth.user_id,
            text=payload.text,
            room_manager=room_manager,
            client_msg_id=payload.client_msg_id,
            thread_root_id=payload.thread_root_id,
            attachments=payload.attachments,
        )
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found"
        ) from exc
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
    if existing is None or existing.is_deleted:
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
    out = _message_to_out(updated)
    await room_manager.publish(
        auth.workspace_id,
        channel_id,
        {
            "type": "message.updated",
            "workspace_id": auth.workspace_id,
            "channel_id": channel_id,
            "message": out.model_dump(mode="json"),
        },
    )
    if clients.arq_pool is not None:
        await clients.arq_pool.enqueue_job(
            "index_message_in_search",
            auth.workspace_id,
            message_id,
        )
    return out


@router.delete(
    "/api/v1/channels/{channel_id}/messages/{message_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["messages"],
)
async def delete_message(
    request: Request,
    channel_id: str,
    message_id: str,
    auth: AuthContext = Depends(get_current_auth),
) -> None:
    existing = await message_repo.find_one(
        auth.workspace_id,
        {"_id": PydanticObjectId(message_id), "channel_id": channel_id},
    )
    if existing is None or existing.is_deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")

    if existing.author_id != auth.user_id and not has_permission(
        auth.role, Permission.MESSAGE_DELETE_ANY
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions to delete this message",
        )

    deleted_at = datetime.now(UTC)
    await message_repo.update_by_id(
        auth.workspace_id,
        message_id,
        {"$set": {"is_deleted": True, "deleted_at": deleted_at, "text": ""}},
    )
    await room_manager.publish(
        auth.workspace_id,
        channel_id,
        {
            "type": "message.deleted",
            "workspace_id": auth.workspace_id,
            "channel_id": channel_id,
            "message_id": message_id,
            "deleted_at": deleted_at.isoformat(),
        },
    )
    await record_audit_event(
        workspace_id=auth.workspace_id,
        actor_id=auth.user_id,
        action="message.deleted",
        target_type="message",
        target_id=message_id,
        ip_address=request.client.host if request.client else None,
        details={"channel_id": channel_id},
    )
    if clients.arq_pool is not None:
        await clients.arq_pool.enqueue_job(
            "index_message_in_search",
            auth.workspace_id,
            message_id,
        )


@router.post(
    "/api/v1/channels/{channel_id}/messages/{message_id}/reactions",
    response_model=ReactionToggleOut,
    tags=["reactions"],
)
async def toggle_reaction(
    channel_id: str,
    message_id: str,
    payload: ToggleReactionIn,
    auth: AuthContext = Depends(require_permission(Permission.MESSAGE_REACT)),
) -> ReactionToggleOut:
    await _assert_channel_access(auth, channel_id)
    try:
        return await toggle_message_reaction(
            workspace_id=auth.workspace_id,
            channel_id=channel_id,
            message_id=message_id,
            user_id=auth.user_id,
            emoji=payload.emoji,
            room_manager=room_manager,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc


# --- Slash Commands & Polls ---


@router.post(
    "/api/v1/channels/{channel_id}/commands",
    response_model=SlashCommandOut,
    tags=["integrations"],
)
async def run_slash_command(
    channel_id: str,
    payload: SlashCommandIn,
    auth: AuthContext = Depends(require_permission(Permission.MESSAGE_SEND)),
    _rl: AuthContext = Depends(rate_limit("slash_commands", capacity=20, refill_per_second=1.0)),
) -> SlashCommandOut:
    await _assert_channel_access(auth, channel_id)
    try:
        return await execute_slash_command(
            workspace_id=auth.workspace_id,
            channel_id=channel_id,
            user_id=auth.user_id,
            command_text=payload.command_text,
            room_manager=room_manager,
            client_msg_id=payload.client_msg_id,
            thread_root_id=payload.thread_root_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post(
    "/api/v1/channels/{channel_id}/polls/{poll_id}/vote",
    response_model=PollOut,
    tags=["integrations"],
)
async def vote_poll(
    channel_id: str,
    poll_id: str,
    payload: PollVoteIn,
    auth: AuthContext = Depends(require_permission(Permission.MESSAGE_REACT)),
) -> PollOut:
    await _assert_channel_access(auth, channel_id)
    try:
        return await vote_on_poll(
            workspace_id=auth.workspace_id,
            channel_id=channel_id,
            poll_id=poll_id,
            user_id=auth.user_id,
            option_index=payload.option_index,
            room_manager=room_manager,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


# --- Scheduled Messages & Cross-Device Drafts ---


@router.get(
    "/api/v1/scheduled-messages",
    response_model=list[ScheduledMessageOut],
    tags=["scheduling"],
)
async def list_scheduled_messages(
    include_completed: bool = Query(default=False),
    auth: AuthContext = Depends(get_current_auth),
) -> list[ScheduledMessageOut]:
    query: dict[str, object] = {"user_id": auth.user_id}
    if not include_completed:
        query["status"] = {"$in": ["pending", "processing"]}
    rows = await scheduled_repo.find_many(
        auth.workspace_id,
        query,
        sort=[("run_at", ASCENDING)],
        limit=100,
    )
    return [scheduled_to_out(row) for row in rows]


@router.post(
    "/api/v1/scheduled-messages",
    response_model=ScheduledMessageOut,
    status_code=status.HTTP_201_CREATED,
    tags=["scheduling"],
)
async def create_scheduled_message(
    payload: ScheduledMessageIn,
    auth: AuthContext = Depends(require_permission(Permission.MESSAGE_SEND)),
) -> ScheduledMessageOut:
    await _assert_channel_access(auth, payload.channel_id)
    run_at = payload.run_at
    if run_at.tzinfo is None:
        run_at = run_at.replace(tzinfo=UTC)
    run_at_utc = run_at.astimezone(UTC)
    if run_at_utc <= datetime.now(UTC) - timedelta(seconds=5):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Scheduled time must be in the future",
        )
    doc = ScheduledMessage(
        workspace_id=auth.workspace_id,
        channel_id=payload.channel_id,
        user_id=auth.user_id,
        text=payload.text,
        kind=payload.kind,
        thread_root_id=payload.thread_root_id,
        client_msg_id=payload.client_msg_id,
        run_at=run_at_utc,
        status="pending",
    )
    inserted = await scheduled_repo.insert(auth.workspace_id, doc)
    return scheduled_to_out(inserted)


@router.delete(
    "/api/v1/scheduled-messages/{scheduled_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["scheduling"],
)
async def cancel_scheduled_message(
    scheduled_id: str,
    auth: AuthContext = Depends(get_current_auth),
) -> None:
    try:
        sched_oid = PydanticObjectId(scheduled_id)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid id") from exc

    existing = await scheduled_repo.find_one(
        auth.workspace_id,
        {"_id": sched_oid, "user_id": auth.user_id},
    )
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Scheduled message not found"
        )
    if existing.status not in {"pending", "failed"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot cancel scheduled message with status '{existing.status}'",
        )
    await scheduled_repo.update_by_id(
        auth.workspace_id,
        scheduled_id,
        {"$set": {"status": "cancelled", "updated_at": datetime.now(UTC)}},
    )


def _draft_to_out(doc: MessageDraft) -> DraftOut:
    return DraftOut(
        id=str(doc.id),
        workspace_id=doc.workspace_id,
        channel_id=doc.channel_id,
        user_id=doc.user_id,
        thread_root_id=doc.thread_root_id,
        text=doc.text,
        updated_at=doc.updated_at,
    )


@router.get("/api/v1/drafts", response_model=list[DraftOut], tags=["scheduling"])
async def list_drafts(auth: AuthContext = Depends(get_current_auth)) -> list[DraftOut]:
    rows = await draft_repo.find_many(
        auth.workspace_id,
        {"user_id": auth.user_id, "text": {"$ne": ""}},
        sort=[("updated_at", DESCENDING)],
        limit=100,
    )
    return [_draft_to_out(r) for r in rows]


@router.put("/api/v1/drafts", response_model=DraftOut | None, tags=["scheduling"])
async def upsert_draft(
    payload: DraftUpsertIn,
    auth: AuthContext = Depends(get_current_auth),
) -> DraftOut | None:
    await _assert_channel_access(auth, payload.channel_id)
    existing = await draft_repo.find_one(
        auth.workspace_id,
        {
            "user_id": auth.user_id,
            "channel_id": payload.channel_id,
            "thread_root_id": payload.thread_root_id,
        },
    )
    cleaned = payload.text.strip()
    if not cleaned:
        if existing is not None:
            await draft_repo.delete_by_id(auth.workspace_id, existing.id)
        return None

    now = datetime.now(UTC)
    if existing is None:
        created = await draft_repo.insert(
            auth.workspace_id,
            MessageDraft(
                workspace_id=auth.workspace_id,
                user_id=auth.user_id,
                channel_id=payload.channel_id,
                thread_root_id=payload.thread_root_id,
                text=payload.text,
                updated_at=now,
            ),
        )
        return _draft_to_out(created)

    updated = await draft_repo.update_by_id(
        auth.workspace_id,
        existing.id,
        {"$set": {"text": payload.text, "updated_at": now}},
    )
    return _draft_to_out(updated or existing)


# --- Incoming HMAC-Signed Webhooks ---


def _webhook_to_out(doc: IncomingWebhook, *, include_secret: bool = False) -> WebhookOut:
    return WebhookOut(
        id=str(doc.id),
        workspace_id=doc.workspace_id,
        channel_id=doc.channel_id,
        name=doc.name,
        description=doc.description,
        secret_preview=doc.secret_preview,
        signing_secret=doc.signing_secret if include_secret else None,
        ingest_path=f"/api/v1/webhooks/{doc.id}/ingest",
        is_active=doc.is_active,
        last_triggered_at=doc.last_triggered_at,
        created_at=doc.created_at,
    )


@router.get("/api/v1/webhooks", response_model=list[WebhookOut], tags=["webhooks"])
async def list_webhooks(
    auth: AuthContext = Depends(require_permission(Permission.WORKSPACE_MANAGE)),
) -> list[WebhookOut]:
    rows = await webhook_repo.find_many(
        auth.workspace_id,
        sort=[("created_at", DESCENDING)],
        limit=100,
    )
    return [_webhook_to_out(w) for w in rows]


@router.post(
    "/api/v1/webhooks",
    response_model=WebhookOut,
    status_code=status.HTTP_201_CREATED,
    tags=["webhooks"],
)
async def create_webhook(
    request: Request,
    payload: CreateWebhookIn,
    auth: AuthContext = Depends(require_permission(Permission.WORKSPACE_MANAGE)),
) -> WebhookOut:
    await _assert_channel_access(auth, payload.channel_id)
    secret, preview = generate_webhook_secret()
    doc = IncomingWebhook(
        workspace_id=auth.workspace_id,
        channel_id=payload.channel_id,
        name=payload.name,
        description=payload.description,
        created_by=auth.user_id,
        signing_secret=secret,
        secret_preview=preview,
    )
    inserted = await webhook_repo.insert(auth.workspace_id, doc)
    await record_audit_event(
        workspace_id=auth.workspace_id,
        actor_id=auth.user_id,
        action="webhook.created",
        target_type="webhook",
        target_id=str(inserted.id),
        ip_address=request.client.host if request.client else None,
        details={"channel_id": payload.channel_id, "name": payload.name},
    )
    return _webhook_to_out(inserted, include_secret=True)


@router.delete(
    "/api/v1/webhooks/{webhook_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["webhooks"],
)
async def delete_webhook(
    request: Request,
    webhook_id: str,
    auth: AuthContext = Depends(require_permission(Permission.WORKSPACE_MANAGE)),
) -> None:
    deleted = await webhook_repo.delete_by_id(auth.workspace_id, webhook_id)
    if deleted == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Webhook not found")
    await record_audit_event(
        workspace_id=auth.workspace_id,
        actor_id=auth.user_id,
        action="webhook.deleted",
        target_type="webhook",
        target_id=webhook_id,
        ip_address=request.client.host if request.client else None,
    )


@router.post(
    "/api/v1/webhooks/{webhook_id}/ingest",
    response_model=MessageOut,
    status_code=status.HTTP_201_CREATED,
    tags=["webhooks"],
)
async def ingest_webhook(
    webhook_id: str,
    request: Request,
    response: Response,
    x_connect_signature: str | None = Header(default=None),
    x_hub_signature_256: str | None = Header(default=None),
) -> MessageOut:
    try:
        webhook_oid = PydanticObjectId(webhook_id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Webhook not found"
        ) from exc

    webhook = await IncomingWebhook.get(webhook_oid)
    if webhook is None or not webhook.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Webhook not found")

    resolved_workspace_id = getattr(request.state, "workspace_id", None)
    if resolved_workspace_id is not None and str(resolved_workspace_id) != webhook.workspace_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Webhook does not belong to the resolved workspace",
        )

    raw_body = await request.body()
    provided_sig = x_connect_signature or x_hub_signature_256
    if not verify_webhook_signature(webhook.signing_secret, raw_body, provided_sig):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid HMAC webhook signature",
        )

    rl = await consume_token_bucket(
        bucket="webhook",
        workspace_id=webhook.workspace_id,
        user_id=f"webhook:{webhook.id}",
        capacity=30,
        refill_per_second=1.0,
    )
    response.headers["X-RateLimit-Remaining"] = str(rl.remaining)
    if not rl.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Webhook rate limit exceeded",
            headers={
                "Retry-After": str(rl.retry_after_seconds),
                "X-RateLimit-Remaining": "0",
            },
        )

    try:
        payload = WebhookIngestIn.model_validate_json(raw_body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid webhook JSON payload",
        ) from exc

    msg_out, _ = await send_channel_message(
        workspace_id=webhook.workspace_id,
        channel_id=webhook.channel_id,
        author_id=f"webhook:{webhook.id}",
        text=payload.text,
        room_manager=room_manager,
        thread_root_id=payload.thread_root_id,
        bot_name=payload.username or webhook.name,
        message_kind="webhook",
    )
    await webhook_repo.update_by_id(
        webhook.workspace_id,
        webhook.id,
        {"$set": {"last_triggered_at": datetime.now(UTC)}},
    )
    return msg_out


# --- Workspace-Scoped Hashed API Keys & Rate-Limited Bot Endpoints ---


def _api_key_to_out(doc: WorkspaceApiKey, *, raw_key: str | None = None) -> ApiKeyOut:
    return ApiKeyOut(
        id=str(doc.id),
        workspace_id=doc.workspace_id,
        name=doc.name,
        key_prefix=doc.key_prefix,
        raw_key=raw_key,
        scopes=doc.scopes,
        rate_limit_capacity=doc.rate_limit_capacity,
        rate_limit_refill_per_second=doc.rate_limit_refill_per_second,
        revoked=doc.revoked,
        last_used_at=doc.last_used_at,
        created_at=doc.created_at,
    )


async def get_api_key_auth(
    request: Request,
    response: Response,
    x_api_key: str | None = Header(default=None),
    credentials: HTTPAuthorizationCredentials | None = Depends(_bot_bearer_scheme),
) -> WorkspaceApiKey:
    raw_token = x_api_key
    if not raw_token and credentials is not None and credentials.scheme.lower() == "bearer":
        raw_token = credentials.credentials
    if not raw_token or not raw_token.startswith("ck_live_"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Valid workspace API key required",
        )

    digest = hash_api_key(raw_token.strip())
    key_doc = await WorkspaceApiKey.find_one({"key_hash": digest})
    if key_doc is None or key_doc.revoked:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked API key",
        )

    resolved_workspace_id = getattr(request.state, "workspace_id", None)
    if resolved_workspace_id is not None and str(resolved_workspace_id) != key_doc.workspace_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="API key does not belong to the resolved workspace",
        )

    rl = await consume_token_bucket(
        bucket="api_key",
        workspace_id=key_doc.workspace_id,
        user_id=f"apikey:{key_doc.id}",
        capacity=key_doc.rate_limit_capacity,
        refill_per_second=key_doc.rate_limit_refill_per_second,
    )
    response.headers["X-RateLimit-Remaining"] = str(rl.remaining)
    if not rl.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="API key rate limit exceeded",
            headers={
                "Retry-After": str(rl.retry_after_seconds),
                "X-RateLimit-Remaining": "0",
            },
        )

    await api_key_repo.update_by_id(
        key_doc.workspace_id,
        key_doc.id,
        {"$set": {"last_used_at": datetime.now(UTC)}},
    )
    return key_doc


@router.get("/api/v1/api-keys", response_model=list[ApiKeyOut], tags=["api-keys"])
async def list_api_keys(
    auth: AuthContext = Depends(require_permission(Permission.WORKSPACE_MANAGE)),
) -> list[ApiKeyOut]:
    rows = await api_key_repo.find_many(
        auth.workspace_id,
        sort=[("created_at", DESCENDING)],
        limit=100,
    )
    return [_api_key_to_out(k) for k in rows]


@router.post(
    "/api/v1/api-keys",
    response_model=ApiKeyOut,
    status_code=status.HTTP_201_CREATED,
    tags=["api-keys"],
)
async def create_api_key(
    request: Request,
    payload: CreateApiKeyIn,
    auth: AuthContext = Depends(require_permission(Permission.WORKSPACE_MANAGE)),
) -> ApiKeyOut:
    raw_key, key_prefix, key_hash = generate_api_key()
    doc = WorkspaceApiKey(
        workspace_id=auth.workspace_id,
        name=payload.name,
        key_prefix=key_prefix,
        key_hash=key_hash,
        scopes=payload.scopes,
        created_by=auth.user_id,
        rate_limit_capacity=payload.rate_limit_capacity,
        rate_limit_refill_per_second=payload.rate_limit_refill_per_second,
    )
    inserted = await api_key_repo.insert(auth.workspace_id, doc)
    await record_audit_event(
        workspace_id=auth.workspace_id,
        actor_id=auth.user_id,
        action="api_key.created",
        target_type="api_key",
        target_id=str(inserted.id),
        ip_address=request.client.host if request.client else None,
        details={"name": payload.name, "key_prefix": key_prefix, "scopes": payload.scopes},
    )
    return _api_key_to_out(inserted, raw_key=raw_key)


@router.delete(
    "/api/v1/api-keys/{key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["api-keys"],
)
async def revoke_api_key(
    request: Request,
    key_id: str,
    auth: AuthContext = Depends(require_permission(Permission.WORKSPACE_MANAGE)),
) -> None:
    updated = await api_key_repo.update_by_id(
        auth.workspace_id,
        key_id,
        {"$set": {"revoked": True}},
    )
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found")
    await record_audit_event(
        workspace_id=auth.workspace_id,
        actor_id=auth.user_id,
        action="api_key.revoked",
        target_type="api_key",
        target_id=key_id,
        ip_address=request.client.host if request.client else None,
    )


@router.get("/api/v1/bot/channels", response_model=list[ChannelOut], tags=["bot"])
async def bot_list_channels(
    key_doc: WorkspaceApiKey = Depends(get_api_key_auth),
) -> list[ChannelOut]:
    if "channels:read" not in key_doc.scopes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="API key lacks 'channels:read' scope",
        )
    channels = await channel_repo.find_many(
        key_doc.workspace_id,
        {"channel_type": "public", "is_private": False},
        sort=[("created_at", ASCENDING)],
    )
    return [
        ChannelOut(
            id=str(ch.id),
            workspace_id=ch.workspace_id,
            name=ch.name,
            slug=ch.slug,
            topic=ch.topic,
            description=ch.description,
            channel_type=ch.channel_type,
            is_private=ch.is_private,
            last_seq=ch.last_seq,
            last_message=ch.last_message,
            dm_participant_ids=ch.dm_participant_ids,
            last_read_seq=0,
            unread_count=ch.last_seq,
            is_member=True,
            muted=False,
            created_by=ch.created_by,
            created_at=ch.created_at,
        )
        for ch in channels
    ]


@router.post(
    "/api/v1/bot/messages",
    response_model=MessageOut,
    status_code=status.HTTP_201_CREATED,
    tags=["bot"],
)
async def bot_post_message(
    payload: ApiKeyMessageIn,
    key_doc: WorkspaceApiKey = Depends(get_api_key_auth),
) -> MessageOut:
    if "messages:write" not in key_doc.scopes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="API key lacks 'messages:write' scope",
        )
    channel = await channel_repo.get_by_id(key_doc.workspace_id, payload.channel_id)
    if channel is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found in workspace"
        )
    msg_out, _ = await send_channel_message(
        workspace_id=key_doc.workspace_id,
        channel_id=payload.channel_id,
        author_id=f"bot:{key_doc.id}",
        text=payload.text,
        room_manager=room_manager,
        client_msg_id=payload.client_msg_id,
        thread_root_id=payload.thread_root_id,
        bot_name=payload.bot_name or key_doc.name,
        message_kind="webhook",
    )
    return msg_out


# ---------------------------------------------------------------------------
# Audio Huddle ICE / STUN / TURN Config
# ---------------------------------------------------------------------------


@router.get("/api/huddle/config", response_model=HuddleConfigOut, tags=["huddles"])
@router.get("/api/v1/huddle/config", response_model=HuddleConfigOut, tags=["huddles"])
async def get_huddle_config(auth: AuthContext = Depends(get_current_auth)) -> HuddleConfigOut:
    settings = get_settings()
    raw_servers = settings.get_huddle_ice_servers(user_id=auth.user_id)
    return HuddleConfigOut(
        ice_servers=[HuddleIceServerOut(**entry) for entry in raw_servers],
        max_participants=settings.huddle_max_participants,
    )


# ---------------------------------------------------------------------------
# Per-Channel Collaborative Canvas / Doc
# ---------------------------------------------------------------------------


@router.get(
    "/api/channels/{channel_id}/canvas",
    response_model=CanvasOut,
    tags=["canvas"],
)
@router.get(
    "/api/v1/channels/{channel_id}/canvas",
    response_model=CanvasOut,
    tags=["canvas"],
)
async def read_channel_canvas(
    channel_id: str,
    auth: AuthContext = Depends(get_current_auth),
) -> CanvasOut:
    channel = await _assert_channel_access(auth, channel_id)
    return await get_channel_canvas(
        workspace_id=auth.workspace_id,
        channel_id=channel_id,
        channel_name=channel.name,
    )


@router.put(
    "/api/channels/{channel_id}/canvas",
    response_model=CanvasOut,
    tags=["canvas"],
)
@router.put(
    "/api/v1/channels/{channel_id}/canvas",
    response_model=CanvasOut,
    tags=["canvas"],
)
async def save_channel_canvas(
    channel_id: str,
    payload: CanvasUpdateIn,
    auth: AuthContext = Depends(require_permission(Permission.MESSAGE_SEND)),
) -> CanvasOut | JSONResponse:
    channel = await _assert_channel_access(auth, channel_id)
    try:
        return await update_channel_canvas(
            workspace_id=auth.workspace_id,
            channel_id=channel_id,
            channel_name=channel.name,
            user_id=auth.user_id,
            expected_version=payload.expected_version,
            blocks=payload.blocks,
            room_manager=room_manager,
        )
    except CanvasConflictError as exc:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": exc.message,
                "code": exc.code,
                "canvas": exc.canvas.model_dump(mode="json"),
            },
        )


@router.post(
    "/api/channels/{channel_id}/canvas/lock",
    response_model=CanvasOut,
    tags=["canvas"],
)
@router.post(
    "/api/v1/channels/{channel_id}/canvas/lock",
    response_model=CanvasOut,
    tags=["canvas"],
)
async def lock_channel_canvas(
    channel_id: str,
    payload: CanvasLockIn,
    auth: AuthContext = Depends(require_permission(Permission.MESSAGE_SEND)),
) -> CanvasOut | JSONResponse:
    channel = await _assert_channel_access(auth, channel_id)
    try:
        return await acquire_canvas_lock(
            workspace_id=auth.workspace_id,
            channel_id=channel_id,
            channel_name=channel.name,
            user_id=auth.user_id,
            block_id=payload.block_id,
            ttl_seconds=payload.ttl_seconds,
            room_manager=room_manager,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except CanvasConflictError as exc:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": exc.message,
                "code": exc.code,
                "canvas": exc.canvas.model_dump(mode="json"),
            },
        )


@router.delete(
    "/api/channels/{channel_id}/canvas/lock",
    response_model=CanvasOut,
    tags=["canvas"],
)
@router.delete(
    "/api/v1/channels/{channel_id}/canvas/lock",
    response_model=CanvasOut,
    tags=["canvas"],
)
async def unlock_channel_canvas(
    channel_id: str,
    block_id: str | None = Query(default=None),
    auth: AuthContext = Depends(require_permission(Permission.MESSAGE_SEND)),
) -> CanvasOut | JSONResponse:
    channel = await _assert_channel_access(auth, channel_id)
    try:
        return await release_canvas_lock(
            workspace_id=auth.workspace_id,
            channel_id=channel_id,
            channel_name=channel.name,
            user_id=auth.user_id,
            block_id=block_id,
            force=auth.role in {"owner", "admin"},
            room_manager=room_manager,
        )
    except CanvasConflictError as exc:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": exc.message,
                "code": exc.code,
                "canvas": exc.canvas.model_dump(mode="json"),
            },
        )
