from collections.abc import Callable
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from tenant_core import TenantScopedRepository

from connect_api.models import Membership, WorkspaceRole
from connect_api.security import (
    ROLE_PERMISSIONS,
    Permission,
    decode_access_token,
    has_permission,
)

bearer_scheme = HTTPBearer(auto_error=False)
membership_repo = TenantScopedRepository(Membership)


@dataclass(frozen=True)
class AuthContext:
    user_id: str
    workspace_id: str
    role: WorkspaceRole
    permissions: frozenset[Permission]


def get_tenant_workspace_id(request: Request) -> str:
    workspace_id = getattr(request.state, "workspace_id", None)
    if not workspace_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Workspace context is required via subdomain or X-Workspace-Slug header",
        )
    return str(workspace_id)


async def get_current_auth(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    workspace_id: str = Depends(get_tenant_workspace_id),
) -> AuthContext:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer access token",
        )

    try:
        claims = decode_access_token(credentials.credentials)
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
        ) from exc

    if claims.workspace_id != workspace_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access token does not belong to the resolved workspace",
        )

    membership = await membership_repo.find_one(workspace_id, {"user_id": claims.user_id})
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User is not a member of this workspace",
        )

    return AuthContext(
        user_id=claims.user_id,
        workspace_id=workspace_id,
        role=membership.role,
        permissions=ROLE_PERMISSIONS[membership.role],
    )


def require_permission(permission: Permission) -> Callable[[AuthContext], AuthContext]:
    """FastAPI dependency enforcing an O(1) permission check."""

    async def _dependency(auth: AuthContext = Depends(get_current_auth)) -> AuthContext:
        if not has_permission(auth.role, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required permission: {permission}",
            )
        return auth

    return _dependency


def require_roles(*allowed_roles: WorkspaceRole) -> Callable[[AuthContext], AuthContext]:
    allowed = frozenset(allowed_roles)

    async def _dependency(auth: AuthContext = Depends(get_current_auth)) -> AuthContext:
        if auth.role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{auth.role}' is not permitted for this action",
            )
        return auth

    return _dependency
