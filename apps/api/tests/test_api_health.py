from connect_api.main import create_app
from connect_api.routes import router
from fastapi.testclient import TestClient


def test_app_registers_expected_routes() -> None:
    app = create_app()
    openapi_paths = set(app.openapi()["paths"].keys())
    assert "/health" in openapi_paths
    assert "/api/v1/workspaces" in openapi_paths
    assert "/api/v1/workspaces/{workspace_id}/members" in openapi_paths
    assert "/api/v1/workspaces/{workspace_id}/channels" in openapi_paths
    assert "/api/v1/workspaces/{workspace_id}/channels/{channel_id}/messages" in openapi_paths
    ws_paths = {getattr(route, "path", None) for route in router.routes}
    assert "/ws/{workspace_id}" in ws_paths


def test_health_endpoint_without_lifespan_clients() -> None:
    app = create_app()
    client = TestClient(app, raise_server_exceptions=False)
    # Call without entering lifespan context to verify degraded status reporting
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "degraded", "mongodb": "error", "redis": "error"}
