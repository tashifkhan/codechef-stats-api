"""Docs pages and crawler files. Byte-identical in every stats API repository."""

import importlib
import json
import re
import shutil
import socket
import subprocess
from dataclasses import replace
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from core import middleware
from routes import docs_shared
from routes.docs import SITE
from routes.docs_assets import DOCS_JS, PLAYGROUND_JS

ROOT = Path(__file__).resolve().parents[1]
app = importlib.import_module("app" if (ROOT / "app.py").exists() else "main").app
PAGES = ("/", "/playground")
CRAWLER_FILES = ("/robots.txt", "/sitemap.xml", "/llms.txt", "/favicon.svg", "/og.png")
EXAMPLE_ORIGIN = "https://stats.example.com"
DOCUMENTED = {e.path: e for e in SITE.endpoints + SITE.legacy}

# Routes that the docs page leaves out on purpose. An entry that stops matching
# a real route fails the test, so this list cannot go stale.
UNDOCUMENTED = {
    # FastAPI's own Swagger route answers first, so this redirect never runs.
    "gfg": {"/docs", "/favicon.ico"},
    # Health check, and the endpoints above with the host in the path.
    "githost": {"/healthz"} | {f"/f/{{host}}{e.path}" for e in SITE.endpoints},
}.get(SITE.key, set())


@pytest.fixture(autouse=True)
def network_calls(monkeypatch):
    """Fail every outgoing connection and remember it."""
    calls = []

    def refuse(*args, **kwargs):
        calls.append(args)
        raise OSError("network access is not allowed in this test")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    return calls


@pytest.fixture
def client():
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def public_client():
    """The docs router with a known origin, for services that have none configured."""
    public = FastAPI()
    public.include_router(docs_shared.build_docs_router(replace(SITE, origin=SITE.origin or EXAMPLE_ORIGIN)))
    return TestClient(public)


class Page(HTMLParser):
    VOID = {"meta", "link", "input", "br", "img", "source"}

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.tags, self.headings, self.links, self.scripts = [], [], [], []
        self.title = ""
        self._open = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if tag in self.VOID:
            return
        entry = {"tag": tag, "attrs": attrs, "text": ""}
        self._open.append(entry)
        if re.fullmatch(r"h[1-6]", tag):
            self.headings.append(entry)
        elif tag == "a":
            self.links.append(entry)
        elif tag == "script":
            self.scripts.append(entry)

    def handle_endtag(self, tag):
        while self._open and self._open.pop()["tag"] != tag:
            pass

    def handle_data(self, data):
        for entry in self._open:
            entry["text"] += data
            if entry["tag"] == "title":
                self.title += data

    def meta(self, name):
        found = [a["content"] for t, a in self.tags if t == "meta" and name in (a.get("name"), a.get("property"))]
        assert len(found) == 1, f"{name}: {found}"
        return found[0]

    def has_meta(self, name):
        return any(t == "meta" and name in (a.get("name"), a.get("property")) for t, a in self.tags)

    def graph(self):
        blocks = [s["text"] for s in self.scripts if s["attrs"].get("type") == "application/ld+json"]
        assert len(blocks) == 1
        data = json.loads(blocks[0])
        assert data["@context"] == "https://schema.org"
        return {node["@type"]: node for node in data["@graph"]}


@pytest.mark.parametrize("path", PAGES)
def test_page_head(public_client, path):
    origin = SITE.origin or EXAMPLE_ORIGIN
    page = Page(public_client.get(path).text)
    description = page.meta("description")
    assert SITE.name in page.title and 30 <= len(page.title) <= 60
    assert 70 <= len(description) <= 160
    canonical = [a["href"] for t, a in page.tags if t == "link" and a.get("rel") == "canonical"]
    assert canonical == [origin + path]
    assert page.meta("og:url") == origin + path
    assert page.meta("og:type") == "website"
    assert page.meta("og:title") == page.meta("twitter:title") == page.title
    assert page.meta("og:description") == page.meta("twitter:description") == description
    assert page.meta("og:image") == page.meta("twitter:image") == f"{origin}/og.png"
    assert page.meta("twitter:card") == "summary_large_image"
    assert "noindex" not in page.meta("robots")


def test_pages_have_different_titles_and_descriptions(client):
    pages = [Page(client.get(path).text) for path in PAGES]
    assert len({p.title for p in pages}) == len(PAGES)
    assert len({p.meta("description") for p in pages}) == len(PAGES)


def test_json_ld_matches_the_visible_page(public_client):
    origin = SITE.origin or EXAMPLE_ORIGIN
    html = public_client.get("/").text
    page = Page(html)
    api = page.graph()["WebAPI"]
    assert api["name"] == page.headings[0]["text"]
    assert api["url"] == origin + "/"
    assert api["provider"]["name"] in html.split("<footer", 1)[1]

    playground = Page(public_client.get("/playground").text)
    graph = playground.graph()
    crumbs = graph["BreadcrumbList"]["itemListElement"]
    assert [c["position"] for c in crumbs] == [1, 2]
    assert [c["item"] for c in crumbs] == [origin + "/", origin + "/playground"]
    trail = public_client.get("/playground").text.split('aria-label="Breadcrumb"', 1)[1].split("</nav>", 1)[0]
    assert all(c["name"] in trail for c in crumbs)
    text = json.dumps([page.graph(), graph])
    assert "aggregateRating" not in text and "FAQPage" not in text


@pytest.mark.parametrize("path", PAGES)
def test_page_structure(client, path):
    html = client.get(path).text
    page = Page(html)
    names = [tag for tag, _ in page.tags]
    assert names.count("main") == names.count("h1") == names.count("header") == names.count("footer") == 1
    levels = [int(h["tag"][1]) for h in page.headings]
    assert levels[0] == 1
    assert all(b - a <= 1 for a, b in zip(levels, levels[1:])), levels
    assert all(h["text"].strip() for h in page.headings)
    ids = [a["id"] for _, a in page.tags if "id" in a]
    assert len(ids) == len(set(ids))
    for link in page.links:
        assert (link["text"].strip() or link["attrs"].get("aria-label", "").strip()), link
        if link["attrs"]["href"].startswith("#"):
            assert link["attrs"]["href"][1:] in ids
    assert all(a.get("alt") for t, a in page.tags if t == "img")
    assert "fonts.googleapis.com" not in html and "fonts.gstatic.com" not in html
    # No render-blocking file: styles are inline and the only linked file is the icon.
    assert not [a for t, a in page.tags if t == "link" and a.get("rel") == "stylesheet"]
    assert not [a for t, a in page.tags if t == "script" and a.get("src")]


def test_landing_covers_every_endpoint_and_the_configured_limits(client):
    html = client.get("/").text
    text = unescape(re.sub(r"<[^>]+>", "", html))
    for endpoint in SITE.endpoints + SITE.legacy:
        assert endpoint.path in text
    limits = SITE.limits
    assert f"{limits.ip_requests} requests per" in text
    assert f"{limits.handle_requests} times per" in text
    assert "/stats/svg" in text and "![" in text
    others = [url for key, _, url, _ in docs_shared.SIBLINGS if key != SITE.key]
    assert len(others) == 7 and all(f'href="{url}"' in html for url in others)
    own = [url for key, _, url, _ in docs_shared.SIBLINGS if key == SITE.key]
    assert len(own) == 1 and (SITE.origin is None or own == [f"{SITE.origin}/"])


def _api_routes(routes):
    """Yield every API route. Newer FastAPI versions nest included routers."""
    for route in routes:
        nested = getattr(route, "original_router", None)
        if nested is not None:
            yield from _api_routes(nested.routes)
        elif isinstance(route, APIRoute):
            yield route


def test_documented_and_real_routes_match():
    docs = {r.path for r in docs_shared.build_docs_router(SITE).routes}
    real = {r.path for r in _api_routes(app.routes)}
    assert docs <= real
    assert real - docs - set(DOCUMENTED) == UNDOCUMENTED - docs
    assert set(DOCUMENTED) <= real
    assert UNDOCUMENTED <= real
    assert SITE.quickstart in DOCUMENTED


def _schema(parameter):
    """Flatten an optional parameter to the schema of its real type."""
    schema = dict(parameter["schema"])
    for option in schema.pop("anyOf", []):
        if option.get("type") != "null":
            schema.update(option)
    return schema


@pytest.mark.parametrize("path", DOCUMENTED)
def test_documented_and_real_parameters_match(path):
    operations = app.openapi()["paths"][path]
    assert set(operations) == {"get"}
    parameters = operations["get"].get("parameters", [])
    real = {p["name"]: _schema(p) for p in parameters if p["in"] == "query"}
    documented = {q.name: q for q in DOCUMENTED[path].query + SITE.common_query}
    assert set(documented) == set(real)
    for name, param in documented.items():
        schema = real[name]
        kind = "string, repeatable" if schema["type"] == "array" else schema["type"]
        assert param.type == kind, name
        assert param.default == schema.get("default"), name
        assert param.minimum == schema.get("minimum"), name
        assert param.maximum == schema.get("maximum"), name
        if "pattern" in schema:
            assert all(re.search(schema["pattern"], option) for option in param.options), name


def test_page_and_llms_show_every_parameter(client):
    html, llms = client.get("/").text, client.get("/llms.txt").text
    for param in {q for e in DOCUMENTED.values() for q in e.query} | set(SITE.common_query):
        assert f"<td><code>{param.name}</code></td>" in html
        assert docs_shared.code_ticks(param.full_description) in html
        assert f"- `{param.name}` ({param.type}): {param.full_description}" in llms


def test_copy_states_its_conditions(client):
    text = unescape(re.sub(r"<[^>]+>", "", client.get("/").text))
    llms = client.get("/llms.txt").text.replace("`", "")
    bare = [path for path, endpoint in DOCUMENTED.items() if not endpoint.envelope]
    for page in (text, llms):
        assert "header need Redis" in page
        assert "message or detail" in page
        assert ("Most JSON responses" in page) == bool(bare)
        assert all(path in page.split("without data:", 1)[1] for path in bare)


def test_examples_match_the_documented_shape():
    for path, endpoint in DOCUMENTED.items():
        if endpoint.example is not None:
            wrapped = isinstance(endpoint.example, dict) and "data" in endpoint.example
            assert wrapped == endpoint.envelope, path


def test_playground_offers_every_endpoint(client):
    page = Page(client.get("/playground").text)
    rows = {a["data-path"]: a for t, a in page.tags if "data-path" in a}
    assert set(rows) == set(DOCUMENTED)
    for path, row in rows.items():
        assert ("data-solo" in row) == bool(DOCUMENTED[path].solo)
    # Run all has one value to fill in, so other endpoints need their own field.
    fields = [a["data-p"] for t, a in page.tags if "data-p" in a]
    assert fields == [name for path in rows for name in re.findall(r"{([^}]+)}", path)[1:]]


def test_playground_buttons_are_separate(client):
    page = Page(client.get("/playground").text)
    ids = {a["id"] for _, a in page.tags if "id" in a}
    heads = [a for t, a in page.tags if t == "button" and a.get("class") == "ep-head"]
    runs = [a for t, a in page.tags if t == "button" and a.get("class") == "pg-run-btn"]
    assert len(heads) == len(runs) == len(DOCUMENTED)
    assert all(a["aria-expanded"] == "false" and a["aria-controls"] in ids for a in heads)
    assert not [a for _, a in page.tags if a.get("role") == "button"]
    assert "keydown" not in PLAYGROUND_JS


def test_scripts_escape_every_attribute_value():
    for script in (DOCS_JS, PLAYGROUND_JS):
        values = re.findall(r"""=\\?"' \+ (\w+)""", script)
        assert set(values) <= {"escHtml", "objUrl"}
    assert PLAYGROUND_JS.count("title=\"' + escHtml(") == 2


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_escape_function():
    source = re.search(r"function escHtml\(s\)\{.*\}", PLAYGROUND_JS).group()
    value = """<b a="1" b='2'>&"""
    script = f"{source}; process.stdout.write(escHtml({json.dumps(value)}))"
    escaped = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout
    assert escaped == "&lt;b a=&quot;1&quot; b=&#39;2&#39;&gt;&amp;"


@pytest.mark.parametrize("path", PAGES + SITE.aliases + ("/docs", "/redoc", "/openapi.json", "/robots.txt", "/llms.txt"))
def test_docs_never_come_from_the_response_store(client, monkeypatch, path):
    """The store keeps entries for hours, which would outlive a deploy."""
    reads = []

    # The middleware reads one key at a time or several at once, depending on its version.
    many = hasattr(middleware, "get_json_many")

    async def stale(key):
        reads.append(key)
        entry = {"status_code": 200, "headers": {}, "media_type": "text/html", "body": middleware.encode_body(b"stale")}
        return [entry] + [None] * (len(key) - 1) if many else entry

    monkeypatch.setattr(middleware, "redis_enabled", lambda: True)
    monkeypatch.setattr(middleware, "get_json_many" if many else "get_json", stale)
    response = client.get(path)
    assert response.status_code == 200
    assert response.content != b"stale" and reads == []


@pytest.mark.parametrize("path", SITE.aliases)
def test_aliases_serve_the_landing_page(client, path):
    assert client.get(path).text == client.get("/").text
    assert client.head(path).status_code == 200


def test_robots(public_client):
    response = public_client.get("/robots.txt")
    assert response.headers["content-type"].startswith("text/plain")
    lines = response.text.splitlines()
    assert "User-agent: *" in lines and "Disallow: /*/" in lines
    assert "Disallow: /" not in lines
    assert f"Sitemap: {SITE.origin or EXAMPLE_ORIGIN}/sitemap.xml" in lines


def test_sitemap(public_client):
    origin = SITE.origin or EXAMPLE_ORIGIN
    response = public_client.get("/sitemap.xml")
    assert response.headers["content-type"].startswith("application/xml")
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    root = ElementTree.fromstring(response.content)
    assert root.tag == f"{ns}urlset"
    locations = [node.text for node in root.iter(f"{ns}loc")]
    assert locations == [origin + "/", origin + "/playground"]
    for location in locations:
        page = Page(public_client.get(location.removeprefix(origin)).text)
        assert page.meta("og:url") == location


def test_llms(client):
    response = client.get("/llms.txt")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text.startswith(f"# {SITE.api_name}\n\n> {SITE.description}\n")
    for endpoint in SITE.endpoints:
        assert f"`GET {endpoint.path}`" in response.text


def test_images(client):
    assert client.get("/favicon.svg").headers["content-type"].startswith("image/svg+xml")
    assert client.get("/favicon.ico").status_code < 400
    image = client.get("/og.png")
    assert image.headers["content-type"] == "image/png"
    assert image.content[:8] == b"\x89PNG\r\n\x1a\n"
    size = tuple(int.from_bytes(image.content[i:i + 4], "big") for i in (16, 20))
    assert size == docs_shared.OG_IMAGE_SIZE


@pytest.mark.parametrize("path", PAGES + CRAWLER_FILES)
def test_served_locally_with_get_and_head(client, network_calls, path):
    get, head = client.get(path), client.head(path)
    expected = 404 if path == "/sitemap.xml" and SITE.origin is None else 200
    assert get.status_code == head.status_code == expected
    assert head.content == b""
    if expected == 200:
        assert get.headers["cache-control"] == head.headers["cache-control"] == "public, max-age=300"
        assert get.headers["cdn-cache-control"] == "public, max-age=300"
        assert "max-age=86400" in get.headers["vercel-cdn-cache-control"]
    else:
        assert get.headers["cache-control"] == "no-store"
    assert network_calls == []


@pytest.mark.parametrize("path", ("/docs", "/redoc", "/openapi.json"))
def test_generated_docs_are_cached_and_not_indexed(client, path):
    for response in (client.get(path), client.head(path)):
        assert response.status_code == 200
        assert response.headers["x-robots-tag"] == "noindex"
        assert response.headers["cache-control"] == "public, max-age=300"


def test_api_responses_keep_their_own_headers(client):
    response = client.get("/healthz/unknown/route")
    assert "x-robots-tag" not in response.headers
    assert "vercel-cdn-cache-control" not in response.headers


@pytest.mark.parametrize("path", PAGES + CRAWLER_FILES)
def test_request_headers_never_reach_the_response(client, path):
    headers = {"host": "evil.example", "x-forwarded-host": "evil.example", "x-forwarded-proto": "http"}
    response = client.get(f"{path}?q=<script>evil</script>", headers=headers)
    assert b"evil" not in response.content


def test_pages_without_an_origin_make_no_url_claims():
    local = FastAPI()
    local.include_router(docs_shared.build_docs_router(replace(SITE, origin=None)))
    client = TestClient(local)
    for path in PAGES:
        html = client.get(path).text
        page = Page(html)
        assert 'rel="canonical"' not in html
        assert not page.has_meta("og:url") and not page.has_meta("og:image")
        assert page.meta("twitter:card") == "summary"
        assert "BreadcrumbList" not in page.graph()
    assert "Sitemap:" not in client.get("/robots.txt").text
    assert client.get("/sitemap.xml").status_code == 404


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("stats.example.com", "https://stats.example.com"),
        ("https://Stats.example.com/", "https://stats.example.com"),
        ("", None),
        ("localhost", None),
        ("example.com/path", None),
        ('example.com"><script>', None),
        ("http://example.com", None),
    ],
)
def test_origin_from_env(monkeypatch, value, expected):
    monkeypatch.delenv("SITE_ORIGIN", raising=False)
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", value)
    assert docs_shared.origin_from_env() == expected


def test_json_ld_cannot_close_its_script_element():
    html = docs_shared.render_landing(replace(SITE, description="</script><script>alert(1)</script>"))
    assert "<script>alert(1)" not in html
