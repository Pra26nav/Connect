import asyncio
import hashlib
import ipaddress
import socket
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
import orjson

UNFURL_CACHE_TTL_SECONDS = 24 * 60 * 60  # 24 hours
MAX_HTML_BYTES = 512 * 1024
MAX_REDIRECTS = 3


class SSRFBlockedError(ValueError):
    """Raised when a URL targets a private, loopback, link-local, or invalid destination."""


def is_public_ip(raw_ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(raw_ip)
    except ValueError:
        return False

    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped

    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        return False

    return bool(addr.is_global)


async def validate_url_ssrf(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise SSRFBlockedError(f"Unsupported URL scheme: {parsed.scheme!r}")
    if parsed.username is not None or parsed.password is not None:
        raise SSRFBlockedError("Embedded credentials in URL are forbidden")
    hostname = parsed.hostname
    if not hostname:
        raise SSRFBlockedError("URL missing hostname")

    # Block literal private/loopback IP hostnames immediately
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        if not is_public_ip(hostname):
            raise SSRFBlockedError(f"Blocked non-public IP address: {hostname}")

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    loop = asyncio.get_running_loop()
    try:
        addr_infos = await loop.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SSRFBlockedError(f"DNS resolution failed for {hostname!r}") from exc

    if not addr_infos:
        raise SSRFBlockedError(f"No DNS records returned for {hostname!r}")

    for info in addr_infos:
        resolved_ip = info[4][0]
        if not is_public_ip(resolved_ip):
            raise SSRFBlockedError(
                f"Resolved IP {resolved_ip!r} for {hostname!r} is in a blocked range"
            )

    return url


class _OpenGraphParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.og: dict[str, str] = {}
        self._in_title = False
        self._title_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        if tag_lower == "title":
            self._in_title = True
            return
        if tag_lower != "meta":
            return

        attr_map = {k.lower(): (v or "") for k, v in attrs}
        prop = attr_map.get("property", "").lower()
        name = attr_map.get("name", "").lower()
        content = attr_map.get("content", "").strip()
        if not content:
            return

        if prop in {"og:title", "og:description", "og:image", "og:site_name"}:
            self.og.setdefault(prop, content)
        elif name == "description":
            self.og.setdefault("description", content)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)

    @property
    def title(self) -> str | None:
        return self.og.get("og:title") or ("".join(self._title_parts).strip() or None)


def _cache_key(url: str) -> str:
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
    return f"unfurl:v1:{digest}"


async def fetch_unfurl_metadata(
    url: str,
    *,
    http_client: httpx.AsyncClient,
    redis_client: Any | None = None,
) -> dict[str, Any] | None:
    if redis_client is not None:
        cached = await redis_client.get(_cache_key(url))
        if cached is not None:
            return orjson.loads(cached)

    current_url = url
    response: httpx.Response | None = None

    for _ in range(MAX_REDIRECTS + 1):
        await validate_url_ssrf(current_url)
        response = await http_client.get(
            current_url,
            follow_redirects=False,
            timeout=5.0,
            headers={"User-Agent": "ConnectBot/1.0 (+https://connect.local)"},
        )
        if response.is_redirect and "location" in response.headers:
            current_url = urljoin(current_url, response.headers["location"])
            continue
        break

    if response is None or response.status_code >= 400:
        return None

    content_type = response.headers.get("content-type", "").lower()
    if "html" not in content_type:
        return None

    html_text = response.content[:MAX_HTML_BYTES].decode("utf-8", errors="ignore")
    parser = _OpenGraphParser()
    parser.feed(html_text)

    title = parser.title
    description = parser.og.get("og:description") or parser.og.get("description")
    image = parser.og.get("og:image")
    site_name = parser.og.get("og:site_name") or urlsplit(current_url).hostname

    if not any([title, description, image]):
        return None

    result = {
        "url": url,
        "title": title[:200] if title else None,
        "description": description[:400] if description else None,
        "image": image,
        "site_name": site_name,
    }

    if redis_client is not None:
        await redis_client.set(
            _cache_key(url),
            orjson.dumps(result),
            ex=UNFURL_CACHE_TTL_SECONDS,
        )

    return result
