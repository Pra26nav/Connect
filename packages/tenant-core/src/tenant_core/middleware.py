import inspect
import ipaddress
import json
import re
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from tenant_core.exceptions import TenantIsolationError

SLUG_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
ASGIApp = Callable[
    [dict[str, Any], Callable[..., Awaitable[Any]], Callable[..., Awaitable[Any]]],
    Awaitable[None],
]


def validate_slug(slug: str) -> str:
    normalized = slug.strip().lower()
    if not SLUG_PATTERN.match(normalized):
        raise TenantIsolationError(f"Invalid workspace slug: {slug!r}")
    return normalized


def _is_ip_address(hostname: str) -> bool:
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        return False


def extract_workspace_slug(
    host: str | None,
    header_slug: str | None,
    *,
    base_domains: Iterable[str] = (),
) -> str | None:
    """Resolve workspace slug from X-Workspace-Slug header or Host subdomain."""
    if header_slug is not None and header_slug.strip():
        return validate_slug(header_slug)

    if not host:
        return None

    hostname = host.split(":", 1)[0].strip().lower().rstrip(".")
    if not hostname or hostname == "localhost" or _is_ip_address(hostname):
        return None

    if hostname.endswith(".localhost"):
        prefix = hostname[: -len(".localhost")]
        if not prefix:
            return None
        candidate = prefix.split(".")[0]
        return validate_slug(candidate)

    for domain in base_domains:
        normalized_domain = domain.strip().lower().lstrip(".")
        suffix = f".{normalized_domain}"
        if hostname.endswith(suffix):
            prefix = hostname[: -len(suffix)]
            if prefix and prefix != "www":
                return validate_slug(prefix.split(".")[0])
            return None

    parts = hostname.split(".")
    if len(parts) >= 3 and parts[0] != "www":
        return validate_slug(parts[0])

    return None


class WorkspaceSlugResolver:
    """Resolves workspace slugs to workspace_id with a 60s Redis cache."""

    def __init__(
        self,
        lookup_fn: Callable[[str], Awaitable[str | None]],
        redis_getter: Callable[[], Any | None] | None = None,
        *,
        ttl_seconds: int = 60,
        cache_prefix: str = "tenant:slug:",
    ) -> None:
        self.lookup_fn = lookup_fn
        self.redis_getter = redis_getter
        self.ttl_seconds = ttl_seconds
        self.cache_prefix = cache_prefix

    def _cache_key(self, slug: str) -> str:
        return f"{self.cache_prefix}{slug}"

    async def _get_redis(self) -> Any | None:
        if self.redis_getter is None:
            return None
        client = self.redis_getter()
        if inspect.isawaitable(client):
            return await client
        return client

    async def resolve(self, slug: str) -> str | None:
        normalized = validate_slug(slug)
        redis_client = await self._get_redis()
        key = self._cache_key(normalized)

        if redis_client is not None:
            cached = await redis_client.get(key)
            if cached is not None:
                if isinstance(cached, bytes):
                    return cached.decode("utf-8")
                return str(cached)

        workspace_id = await self.lookup_fn(normalized)
        if workspace_id is not None and redis_client is not None:
            await redis_client.set(key, workspace_id, ex=self.ttl_seconds)

        return workspace_id

    async def invalidate(self, slug: str) -> None:
        normalized = validate_slug(slug)
        redis_client = await self._get_redis()
        if redis_client is not None:
            await redis_client.delete(self._cache_key(normalized))


class TenantResolutionMiddleware:
    """ASGI middleware extracting workspace slug and injecting workspace_id into request.state."""

    def __init__(
        self,
        app: ASGIApp,
        resolver: WorkspaceSlugResolver,
        *,
        header_name: str = "x-workspace-slug",
        base_domains: tuple[str, ...] = (),
    ) -> None:
        self.app = app
        self.resolver = resolver
        self.header_bytes = header_name.lower().encode("latin-1")
        self.base_domains = base_domains

    @staticmethod
    async def _send_json_error(
        send: Callable[..., Awaitable[Any]],
        status_code: int,
        detail: str,
        code: str,
    ) -> None:
        body = json.dumps({"detail": detail, "code": code}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status_code,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[..., Awaitable[Any]],
        send: Callable[..., Awaitable[Any]],
    ) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in scope.get("headers", [])
        }
        host = headers.get("host")
        header_slug = headers.get(self.header_bytes.decode("latin-1"))

        state = scope.setdefault("state", {})
        state["workspace_id"] = None
        state["workspace_slug"] = None

        try:
            slug = extract_workspace_slug(
                host, header_slug, base_domains=self.base_domains
            )
        except TenantIsolationError as exc:
            if scope["type"] == "http":
                await self._send_json_error(send, 400, str(exc), "INVALID_WORKSPACE_SLUG")
                return
            await send({"type": "websocket.close", "code": 4400})
            return

        if slug is not None:
            workspace_id = await self.resolver.resolve(slug)
            if workspace_id is None:
                if scope["type"] == "http":
                    await self._send_json_error(
                        send,
                        404,
                        f"Workspace '{slug}' not found",
                        "WORKSPACE_NOT_FOUND",
                    )
                    return
                await send({"type": "websocket.close", "code": 4404})
                return
            state["workspace_id"] = workspace_id
            state["workspace_slug"] = slug

        await self.app(scope, receive, send)
