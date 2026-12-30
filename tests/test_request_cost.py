"""What a request costs: store calls, upstream calls and time to the response."""

import asyncio

import fakeredis
import pytest
from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.testclient import TestClient

from core import cache, middleware, runtime
from core.runtime import RequestBudgetMiddleware as Budget


class FakeRedis:
    """Counts commands and keeps string values, like the real store."""

    def __init__(self):
        self.data, self.calls = {}, []

    async def mget(self, keys):
        self.calls.append(("mget", tuple(keys)))
        return [self.data.get(key) for key in keys]

    async def get(self, key):
        self.calls.append(("get", key))
        return self.data.get(key)

    async def setex(self, key, ttl, value):
        self.calls.append(("setex", key))
        self.data[key] = value
        return True

    async def set(self, key, value, ex=None, nx=False):
        self.calls.append(("set", key))
        return True

    async def eval(self, script, numkeys, *args):
        self.calls.append(("eval", numkeys))
        return [1, 0, 0]

    def names(self):
        return [name for name, _ in self.calls]


@pytest.fixture
def store(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(cache, "get_redis", lambda: fake)
    if hasattr(cache, "_oracle_url"):
        monkeypatch.setattr(cache, "_oracle_url", lambda: None)
    monkeypatch.setattr(middleware, "redis_enabled", lambda: True)
    return fake


def _app(served):
    app = FastAPI()

    # Included routers are nested in newer FastAPI versions, like the docs router.
    files = APIRouter()

    @files.get("/robots.txt")
    async def robots():
        return {"real": True}

    app.include_router(files)

    @app.get("/{username}")
    async def summary(username: str):
        served.append(username)
        return {"status": "success", "username": username}

    @app.get("/{username}/profile")
    async def profile(username: str):
        served.append(username)
        if username == "ghost":
            raise HTTPException(404, "User not found")
        return {"status": "success", "username": username}

    app.add_middleware(middleware.CacheRateLimitMiddleware, platform="test")
    app.add_middleware(Budget)
    return app


def test_unknown_path_does_not_mark_the_user_unknown(store):
    served = []
    with TestClient(_app(served)) as client:
        assert client.get("/alice/nope").status_code == 404
        assert client.get("/alice/profile").status_code == 200
        assert client.get("/ghost/profile").status_code == 404
        repeat = client.get("/ghost/profile")
    assert repeat.headers["x-cache"] == "NEGATIVE-HIT"
    assert served == ["alice", "ghost"]


@pytest.mark.parametrize("path", ["/ads.txt", "/.env", "/wp-login.php", "/sw.js", "/index.html", "/favicon.png"])
def test_crawler_files_never_reach_the_username_route(store, path):
    served = []
    with TestClient(_app(served)) as client:
        response = client.get(path)
    assert response.status_code == 404
    assert "s-maxage=86400" in response.headers["cache-control"]
    assert served == [] and store.calls == []


def test_a_served_file_skips_the_store(store):
    served = []
    with TestClient(_app(served)) as client:
        assert client.get("/robots.txt").json() == {"real": True}
    assert served == [] and store.calls == []


@pytest.mark.parametrize("handle", ["al.ice", "alex.png", "alex.json", "alex.js"])
def test_dotted_handles_are_looked_up_cached_and_limited(store, monkeypatch, handle):
    from core import rate_limit

    if hasattr(rate_limit, "_enabled"):
        monkeypatch.setattr(rate_limit, "_enabled", lambda: True)
    served = []
    with TestClient(_app(served)) as client:
        summary = client.get(f"/{handle}")
        if not middleware.HANDLES_MAY_HAVE_DOTS:
            assert summary.status_code == 404 and served == []
            return
        assert summary.headers["x-cache"] == "MISS"
        assert client.get(f"/{handle}").headers["x-cache"] == "HIT"
        assert client.get(f"/{handle}/profile").headers["x-cache"] == "MISS"
        assert served == [handle, handle]

        async def refused(*args):
            return [0, 30, 1]

        store.eval = refused
        assert client.get(f"/{handle}/other").status_code == 429


def test_store_calls_per_hit_and_miss(store, monkeypatch):
    from core import rate_limit

    if hasattr(rate_limit, "_enabled"):
        monkeypatch.setattr(rate_limit, "_enabled", lambda: True)
    with TestClient(_app([])) as client:
        client.get("/alice/profile")
        assert store.names() == ["mget", "eval", "setex"]
        store.calls.clear()
        assert client.get("/alice/profile").headers["x-cache"] == "HIT"
        assert store.names() == ["mget"]


def test_response_is_sent_before_the_store_write_finishes_in_time(store):
    events = []
    write = store.setex

    async def slow_write(key, ttl, value):
        events.append("write started")
        await asyncio.sleep(0.02)
        await write(key, ttl, value)
        events.append("write finished")
        return True

    store.setex = slow_write

    async def call():
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            if message["type"] == "http.response.body" and not message.get("more_body"):
                events.append("sent")

        await _app([])({
            "type": "http", "method": "GET", "path": "/alice/profile", "raw_path": b"/alice/profile",
            "query_string": b"", "headers": [], "client": ("1.2.3.4", 1), "server": ("test", 80),
            "scheme": "http", "http_version": "1.1", "root_path": "",
        }, receive, send)
        events.append("app returned")

    asyncio.run(call())
    # Vercel may freeze the instance once the app returns.
    assert events == ["sent", "write started", "write finished", "app returned"]


def test_stalled_deferred_write_is_bounded(monkeypatch):
    monkeypatch.setattr(runtime, "DEFERRED_GRACE_SECONDS", 0.02)

    async def stalled():
        await asyncio.sleep(60)

    async def run():
        current = runtime.RequestState(0.0, None)
        current.deferred.append(stalled)
        await asyncio.wait_for(runtime.run_deferred(current), 1)
        assert current.deferred == []

    asyncio.run(run())


def test_large_envelopes_keep_the_same_json():
    import json

    from fastapi.encoders import jsonable_encoder

    from models.canonical import Heatmap, envelope_response, make_envelope
    from models.canonical.heatmap import HeatDay

    envelope = make_envelope("al\u00e9x", Heatmap(dailyContributions=[HeatDay(date="2024-01-01", count=3, level=1)]))
    expected = json.dumps(jsonable_encoder(envelope), ensure_ascii=False, separators=(",", ":")).encode()
    assert envelope_response(envelope).body == expected


def test_stored_bodies_are_compressed_and_round_trip():
    body = b'{"date":"2024-01-01","count":3,"level":1},' * 500
    stored = cache.encode_body(body)
    assert cache.decode_body(stored) == body
    assert len(stored) < len(body) / 10


def _real_store(monkeypatch):
    """A Redis that runs the Lua scripts."""
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    monkeypatch.setattr(cache, "get_redis", lambda: redis)
    if hasattr(cache, "_oracle_url"):
        monkeypatch.setattr(cache, "_oracle_url", lambda: None)
    return redis


def test_rate_limit_script_on_redis(monkeypatch):
    from core import rate_limit

    if hasattr(rate_limit, "_enabled"):
        monkeypatch.setattr(rate_limit, "_enabled", lambda: True)

    async def run():
        redis = _real_store(monkeypatch)

        async def check():
            result = await rate_limit.check_rate_limits([("ip:x", 3, "ip"), ("handle:y", 2, "handle")], 60)
            return result.allowed, result.limited_by, result.limit

        assert await check() == (True, None, None)
        assert await check() == (True, None, None)
        assert 0 < await redis.ttl("rl:ip:x") <= 60
        assert await check() == (False, "handle", 2)
        # The handle backoff answers without charging the handle again.
        assert await check() == (False, "ip", 3)
        assert await redis.get("rl:handle:y") == "3"
        # A blocked IP charges nothing.
        assert await check() == (False, "ip", 3)
        assert await redis.get("rl:ip:x") == "4"
        first = await redis.ttl("backoff:ip:x")
        await redis.delete("backoff:ip:x")
        assert await check() == (False, "ip", 3)
        assert await redis.ttl("backoff:ip:x") > first
        # A new window clears the strikes.
        await redis.delete("backoff:ip:x", "rl:ip:x", "backoff:handle:y", "rl:handle:y")
        assert await check() == (True, None, None)
        assert await redis.get("violations:ip:x") is None

    asyncio.run(run())


def _request_state():
    import time

    return runtime.RequestState(time.monotonic() + 5, None)


async def _fetch(source, value, current):
    async def produce():
        return value

    token = runtime.state.set(current)
    try:
        return await source.source("k", produce)
    finally:
        runtime.state.reset(token)


async def _flush(current):
    token = runtime.state.set(current)
    try:
        await runtime.run_deferred(current)
    finally:
        runtime.state.reset(token)


def test_an_older_deferred_write_keeps_the_newer_entry(monkeypatch):
    from core import source

    monkeypatch.setattr(source, "redis_enabled", lambda: True)

    async def run():
        redis = _real_store(monkeypatch)
        first, second = _request_state(), _request_state()
        assert await _fetch(source, "old", first) == "old"
        # The second request finds the lease taken, stops waiting and fetches.
        assert await _fetch(source, "new", second) == "new"
        await _flush(second)
        await _flush(first)
        keys = [key for key in await redis.keys("source:v1:*") if not key.endswith(":lease")]
        assert len(keys) == 1
        assert (await cache.get_json(keys[0]))["data"] == "new"
        assert 0 < await redis.ttl(keys[0]) <= 3600

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["stalled", "refused"])
def test_a_failed_write_releases_the_lease(monkeypatch, failure):
    from core import source

    monkeypatch.setattr(source, "redis_enabled", lambda: True)
    monkeypatch.setattr(runtime, "DEFERRED_GRACE_SECONDS", 0.4)

    async def broken(*args):
        if failure == "stalled":
            await asyncio.sleep(60)

    monkeypatch.setattr(source, "set_json_if_newer", broken)

    async def run():
        redis = _real_store(monkeypatch)
        current = _request_state()
        await _fetch(source, "value", current)
        assert len(await redis.keys("*:lease")) == 1
        current.deadline = 0.0  # the request used its whole budget
        await asyncio.wait_for(_flush(current), 1)
        assert await redis.keys("*:lease") == []

    asyncio.run(run())


def test_telemetry_stays_inside_the_invocation_limit(monkeypatch):
    import time

    from core import analytics

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://collector.test")
    monkeypatch.setattr(analytics, "INVOCATION_SECONDS", 0.1)
    sent = []

    async def stalled(self, payload):
        sent.append(payload)
        await asyncio.sleep(60)

    monkeypatch.setattr(analytics.AnalyticsMiddleware, "_send_now", stalled)

    async def call(delay):
        async def app(scope, receive, send):
            await asyncio.sleep(delay)

        scope = {"type": "http", "method": "GET", "path": "/alice", "query_string": b"", "headers": []}
        started = time.monotonic()
        await analytics.AnalyticsMiddleware(app, api="test", wait=True)(scope, None, None)
        return time.monotonic() - started

    assert asyncio.run(call(0)) < 1
    assert len(sent) == 1
    asyncio.run(call(0.15))  # nothing left, so no attempt
    assert len(sent) == 1
