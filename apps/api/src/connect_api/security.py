import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from connect_api.config import Settings, get_settings
from connect_api.models import WorkspaceRole

_password_hasher = PasswordHasher()


class Permission(StrEnum):
    WORKSPACE_MANAGE = "workspace:manage"
    WORKSPACE_BILLING = "workspace:billing"
    MEMBER_INVITE = "member:invite"
    MEMBER_MANAGE_ROLES = "member:manage_roles"
    CHANNEL_CREATE_PUBLIC = "channel:create_public"
    CHANNEL_CREATE_PRIVATE = "channel:create_private"
    CHANNEL_JOIN_PUBLIC = "channel:join_public"
    CHANNEL_ARCHIVE = "channel:archive"
    MESSAGE_SEND = "message:send"
    MESSAGE_EDIT_OWN = "message:edit_own"
    MESSAGE_DELETE_ANY = "message:delete_any"
    MESSAGE_REACT = "message:react"


ROLE_PERMISSIONS: dict[WorkspaceRole, frozenset[Permission]] = {
    "owner": frozenset(Permission),
    "admin": frozenset(
        {
            Permission.WORKSPACE_MANAGE,
            Permission.MEMBER_INVITE,
            Permission.MEMBER_MANAGE_ROLES,
            Permission.CHANNEL_CREATE_PUBLIC,
            Permission.CHANNEL_CREATE_PRIVATE,
            Permission.CHANNEL_JOIN_PUBLIC,
            Permission.CHANNEL_ARCHIVE,
            Permission.MESSAGE_SEND,
            Permission.MESSAGE_EDIT_OWN,
            Permission.MESSAGE_DELETE_ANY,
            Permission.MESSAGE_REACT,
        }
    ),
    "member": frozenset(
        {
            Permission.CHANNEL_CREATE_PUBLIC,
            Permission.CHANNEL_CREATE_PRIVATE,
            Permission.CHANNEL_JOIN_PUBLIC,
            Permission.MESSAGE_SEND,
            Permission.MESSAGE_EDIT_OWN,
            Permission.MESSAGE_REACT,
        }
    ),
    "guest": frozenset(
        {
            Permission.MESSAGE_SEND,
            Permission.MESSAGE_EDIT_OWN,
            Permission.MESSAGE_REACT,
        }
    ),
}


def has_permission(role: WorkspaceRole, permission: Permission) -> bool:
    """O(1) permission check against the precomputed role matrix."""
    return permission in ROLE_PERMISSIONS.get(role, frozenset())


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    if not password_hash:
        return False
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


@dataclass(frozen=True)
class AccessTokenClaims:
    user_id: str
    workspace_id: str
    role: WorkspaceRole
    jti: str
    exp: int


def create_access_token(
    *,
    user_id: str,
    workspace_id: str,
    role: WorkspaceRole,
    settings: Settings | None = None,
) -> tuple[str, int]:
    cfg = settings or get_settings()
    now = datetime.now(UTC)
    exp = now + timedelta(seconds=cfg.jwt_access_ttl_seconds)
    payload = {
        "sub": user_id,
        "user_id": user_id,
        "workspace_id": workspace_id,
        "role": role,
        "type": "access",
        "jti": str(uuid4()),
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    token = jwt.encode(payload, cfg.jwt_secret_key, algorithm=cfg.jwt_algorithm)
    return token, cfg.jwt_access_ttl_seconds


def decode_access_token(
    token: str,
    settings: Settings | None = None,
) -> AccessTokenClaims:
    cfg = settings or get_settings()
    payload = jwt.decode(
        token,
        cfg.jwt_secret_key,
        algorithms=[cfg.jwt_algorithm],
    )
    if payload.get("type") != "access":
        raise jwt.InvalidTokenError("Invalid token type")
    user_id = payload.get("user_id") or payload.get("sub")
    workspace_id = payload.get("workspace_id")
    role = payload.get("role")
    if not user_id or not workspace_id or role not in ROLE_PERMISSIONS:
        raise jwt.InvalidTokenError("Incomplete token claims")
    return AccessTokenClaims(
        user_id=str(user_id),
        workspace_id=str(workspace_id),
        role=role,
        jti=str(payload.get("jti", "")),
        exp=int(payload["exp"]),
    )


def generate_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_refresh_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
