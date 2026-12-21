from connect_api.main import create_app
from connect_api.ws import ws_router
from fastapi.testclient import TestClient


def test_app_registers_expected_routes() -> None:
    app = create_app()
    openapi_paths = set(app.openapi()["paths"].keys())
    assert "/health" in openapi_paths
    assert "/api/auth/register" in openapi_paths
    assert "/api/auth/login" in openapi_paths
    assert "/api/auth/demo-login" in openapi_paths
    assert "/api/auth/logout" in openapi_paths
    assert "/api/invites" in openapi_paths
    assert "/api/invites/{code}/accept" in openapi_paths
    assert "/api/workspaces" in openapi_paths
    assert "/api/channels" in openapi_paths
    assert "/api/channels/{channel_id}/messages" in openapi_paths
    assert "/api/channels/{channel_id}/read" in openapi_paths
    assert "/api/v1/auth/refresh" in openapi_paths
    assert "/api/v1/auth/logout" in openapi_paths
    assert "/api/v1/auth/me" in openapi_paths
    assert "/api/v1/invites" in openapi_paths
    assert "/api/v1/invites/{code}/accept" in openapi_paths
    assert "/api/v1/workspaces" in openapi_paths
    assert "/api/v1/members" in openapi_paths
    assert "/api/v1/channels" in openapi_paths
    assert "/api/v1/channels/{channel_id}/join" in openapi_paths
    assert "/api/v1/channels/{channel_id}/read" in openapi_paths
    assert "/api/search" in openapi_paths
    assert "/api/channels/{channel_id}/catch-me-up" in openapi_paths
    assert "/api/workspace/ask" in openapi_paths
    assert "/api/workspace/theme" in openapi_paths
    assert "/api/admin/analytics" in openapi_paths
    assert "/api/v1/presence" in openapi_paths
    assert "/api/v1/uploads/presign" in openapi_paths
    assert "/api/v1/notifications" in openapi_paths
    assert "/api/v1/notifications/read" in openapi_paths
    assert "/api/v1/audit-events" in openapi_paths
    assert "/api/v1/channels/{channel_id}/mute" in openapi_paths
    assert "/api/v1/channels/{channel_id}/messages" in openapi_paths
    assert "/api/v1/channels/{channel_id}/messages/{message_id}/reactions" in openapi_paths
    assert "/api/v1/channels/{channel_id}/commands" in openapi_paths
    assert "/api/v1/channels/{channel_id}/polls/{poll_id}/vote" in openapi_paths
    assert "/api/v1/scheduled-messages" in openapi_paths
    assert "/api/v1/drafts" in openapi_paths
    assert "/api/v1/webhooks" in openapi_paths
    assert "/api/v1/webhooks/{webhook_id}/ingest" in openapi_paths
    assert "/api/v1/api-keys" in openapi_paths
    assert "/api/v1/bot/channels" in openapi_paths
    assert "/api/v1/bot/messages" in openapi_paths
    ws_paths = {getattr(route, "path", None) for route in ws_router.routes}
    assert "/ws" in ws_paths


def test_health_endpoint_without_lifespan_clients() -> None:
    app = create_app()
    client = TestClient(app, raise_server_exceptions=False)
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "degraded", "mongodb": "error", "redis": "error"}
