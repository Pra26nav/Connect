from typing import Any

from tenant_core import TenantScopedRepository

from connect_api.models import AuditEvent, AuditMeta

audit_repo = TenantScopedRepository(AuditEvent)


async def record_audit_event(
    *,
    workspace_id: str,
    actor_id: str,
    action: str,
    target_type: str,
    target_id: str | None = None,
    ip_address: str | None = None,
    details: dict[str, Any] | None = None,
) -> AuditEvent:
    event = AuditEvent(
        workspace_id=workspace_id,
        meta=AuditMeta(workspace_id=workspace_id, actor_id=actor_id, action=action),
        actor_id=actor_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        ip_address=ip_address,
        details=details or {},
    )
    return await audit_repo.insert(workspace_id, event)
