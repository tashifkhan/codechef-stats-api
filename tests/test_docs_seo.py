"""Docs pages and crawler files. Byte-identical in every stats API repository."""

import importlib
import json
import re
import socket
from dataclasses import replace
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routes import docs_shared
from routes.docs import SITE

ROOT = Path(__file__).resolve().parents[1]
app = importlib.import_module("app" if (ROOT / "app.py").exists() else "main").app
PAGES = ("/", "/playground")
CRAWLER_FILES = ("/robots.txt", "/sitemap.xml", "/llms.txt", "/favicon.svg", "/og.png")
EXAMPLE_ORIGIN = "https://stats.example.com"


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


def test_documented_endpoints_exist():
    documented = {e.path for e in SITE.endpoints + SITE.legacy}
    assert documented <= set(app.openapi()["paths"])
    assert SITE.quickstart in documented


def test_documented_query_parameters_exist():
    paths = app.openapi()["paths"]
    for endpoint in SITE.endpoints + SITE.legacy:
        real = {p["name"] for p in paths[endpoint.path]["get"].get("parameters", []) if p["in"] == "query"}
        assert {q.name for q in endpoint.query} <= real, endpoint.path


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
