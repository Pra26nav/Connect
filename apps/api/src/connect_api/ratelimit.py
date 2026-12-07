import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Response, status
from redis.exceptions import ResponseError

from connect_api.config import get_settings
from connect_api.db import clients
from connect_api.deps import AuthContext, get_current_auth

_TOKEN_BUCKET_LUA = """
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local refill_rate = tonumber(ARGV[2])
local now_ms = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])

local data = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(data[1])
local last_ts = tonumber(data[2])

if tokens == nil or last_ts == nil then
  tokens = capacity
  last_ts = now_ms
else
  local elapsed_sec = math.max(0, (now_ms - last_ts) / 1000.0)
  tokens = math.min(capacity, tokens + (elapsed_sec * refill_rate))
  last_ts = now_ms
end

local allowed = 0
local retry_after_ms = 0
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
else
  local deficit = cost - tokens
  retry_after_ms = math.ceil((deficit / refill_rate) * 1000.0)
end

local ttl_ms = math.max(1000, math.ceil((capacity / refill_rate) * 1000.0) * 2)
redis.call('HSET', key, 'tokens', tostring(tokens), 'ts', tostring(last_ts))
redis.call('PEXPIRE', key, ttl_ms)

return {allowed, math.floor(tokens), retry_after_ms}
"""


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    remaining: int
    retry_after_seconds: int


async def consume_token_bucket(
    *,
    bucket: str,
    workspace_id: str,
    user_id: str,
    capacity: int,
    refill_per_second: float,
    cost: int = 1,
) -> RateLimitResult:
    redis_client = clients.redis_client
    if redis_client is None:
        return RateLimitResult(allowed=True, remaining=capacity, retry_after_seconds=0)

    key = f"ratelimit:{bucket}:{workspace_id}:{user_id}"
    now_ms = int(time.time() * 1000)

    try:
        raw = await redis_client.eval(
            _TOKEN_BUCKET_LUA,
            1,
            key,
            str(capacity),
            str(refill_per_second),
            str(now_ms),
            str(cost),
        )
        allowed = bool(int(raw[0]))
        remaining = int(raw[1])
        retry_after_ms = int(raw[2])
        return RateLimitResult(
            allowed=allowed,
            remaining=remaining,
            retry_after_seconds=math.ceil(retry_after_ms / 1000) if retry_after_ms else 0,
        )
    except (ResponseError, NotImplementedError):
        # Fallback when Redis mock lacks Lua engine (e.g., fakeredis without lupa)
        data = await redis_client.hgetall(key)
        if not data or "tokens" not in data or "ts" not in data:
            tokens = float(capacity)
        else:
            prev_tokens = float(data["tokens"])
            prev_ts = float(data["ts"])
            elapsed_sec = max(0.0, (now_ms - prev_ts) / 1000.0)
            tokens = min(float(capacity), prev_tokens + elapsed_sec * refill_per_second)

        allowed = tokens >= cost
        retry_after_sec = 0
        if allowed:
            tokens -= cost
        else:
            deficit = cost - tokens
            retry_after_sec = max(1, math.ceil(deficit / refill_per_second))

        ttl_sec = max(1, math.ceil((capacity / refill_per_second) * 2))
        await redis_client.hset(key, mapping={"tokens": str(tokens), "ts": str(now_ms)})
        await redis_client.expire(key, ttl_sec)
        return RateLimitResult(
            allowed=allowed,
            remaining=math.floor(tokens),
            retry_after_seconds=retry_after_sec,
        )


def rate_limit(
    bucket: str,
    *,
    capacity: int | None = None,
    refill_per_second: float | None = None,
) -> Callable[[Response, AuthContext], Awaitable[AuthContext]]:
    async def _dependency(
        response: Response,
        auth: AuthContext = Depends(get_current_auth),
    ) -> AuthContext:
        cfg = get_settings()
        cap = capacity if capacity is not None else cfg.rate_limit_capacity
        rate = (
            refill_per_second
            if refill_per_second is not None
            else cfg.rate_limit_refill_per_second
        )
        result = await consume_token_bucket(
            bucket=bucket,
            workspace_id=auth.workspace_id,
            user_id=auth.user_id,
            capacity=cap,
            refill_per_second=rate,
        )
        response.headers["X-RateLimit-Remaining"] = str(result.remaining)
        if not result.allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded",
                headers={
                    "Retry-After": str(result.retry_after_seconds),
                    "X-RateLimit-Remaining": "0",
                },
            )
        return auth

    return _dependency
