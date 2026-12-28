"""What a request costs: store calls, upstream calls and time to the response."""

import asyncio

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


def test_a_served_file_and_a_dotted_handle_still_work(store):
    served = []
    with TestClient(_app(served)) as client:
        assert client.get("/robots.txt").json() == {"real": True}
        assert client.get("/al.ice/profile").headers["x-cache"] == "MISS"
        assert client.get("/al.ice/profile").headers["x-cache"] == "HIT"
    assert served == ["al.ice"]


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


def test_response_is_sent_before_the_store_write(store):
    events = []
    write = store.setex

    async def slow_write(key, ttl, value):
        events.append("write")
        return await write(key, ttl, value)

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

    asyncio.run(call())
    assert events[-1] == "write" and "sent" in events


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
