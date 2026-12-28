"""Atomic counters and backoff, in one bounded store call per dimension."""

import time
from dataclasses import dataclass

from core.cache import command
from core.config import settings


# KEYS: backoff, counter and violations for each dimension, in order.
# ARGV: window, backoff base, backoff max, then one limit per dimension.
# Returns {allowed, seconds to wait, dimension index}. A blocked dimension
# stops the script, so later buckets are never charged for a refused request.
RATE_SCRIPT = """
local window, base, cap = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
local marks = {}
for i = 1, #KEYS, 3 do marks[#marks+1] = KEYS[i] end
marks = redis.call('MGET', unpack(marks))
for i = 1, #KEYS / 3 do
 local backoff, counter, strikes = KEYS[i*3-2], KEYS[i*3-1], KEYS[i*3]
 if marks[i] then
  local wait = redis.call('TTL', backoff)
  if wait > 0 then return {0, wait, i-1} end
 end
 local count = redis.call('INCR', counter)
 if count == 1 then
  redis.call('EXPIRE', counter, window)
  redis.call('DEL', strikes)
 end
 if count > tonumber(ARGV[3+i]) then
  if redis.call('TTL', counter) < 0 then redis.call('EXPIRE', counter, window) end
  local violations = redis.call('INCR', strikes)
  redis.call('EXPIRE', strikes, cap)
  local delay = math.max(1, math.floor(math.min(base * 2^math.min(violations-1, 20), cap)))
  redis.call('SET', backoff, '1', 'EX', delay)
  return {0, delay, i-1}
 end
end
return {1, 0, 0}
"""


@dataclass
class RateLimitResult:
    allowed: bool
    retry_after: int = 0
    limited_by: str | None = None
    limit: int | None = None
    remaining: int | None = None
    reset_at: int | None = None


async def check_rate_limits(dimensions, window_seconds):
    """Check every (key, limit, label) in one store call, in order.

    A missing, slow or unexpected reply allows the request.
    """
    keys = [prefix + key for key, _, _ in dimensions for prefix in ("backoff:", "rl:", "violations:")]
    result = await command(
        "eval", RATE_SCRIPT, len(keys), *keys, window_seconds,
        settings.rate_limit_backoff_base_seconds, settings.rate_limit_backoff_max_seconds,
        *(limit for _, limit, _ in dimensions),
    )
    try:
        allowed, wait, index = (int(value) for value in result)
    except (TypeError, ValueError):
        return RateLimitResult(allowed=True)
    if allowed:
        return RateLimitResult(allowed=True)
    _, limit, label = dimensions[index]
    wait = max(1, wait)
    return RateLimitResult(False, wait, label, limit, 0, int(time.time()) + wait)


async def enforce_rate_limit():
    # Kept for existing dependency imports. Middleware owns the actual checks.
    return None
