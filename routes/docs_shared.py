"""Docs pages and crawler files shared by every stats API.

This file is byte-identical in every stats API repository. Values that differ
per service live in ``routes/docs.py`` as a ``Site``. Copy this file to the
other repositories when you change it.

The router built here must be registered before ``/{username}``. Otherwise
``/robots.txt`` and friends are treated as usernames and scrape the upstream.
Nothing in a page comes from the request, so a forged Host header cannot reach
a canonical URL.
"""

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from routes.docs_assets import (
    BASE_CSS,
    CODETRACE_ICON,
    DOCS_JS,
    GITHUB_ICON,
    LOGO_PATHS,
    PLAYGROUND_CSS,
    PLAYGROUND_JS,
    POSTHOG_JS,
    SEARCH_SVG,
)

CODETRACE_URL = "https://codetrace.xyz/"
AUTHOR_NAME = "Tashif Ahmad Khan"
AUTHOR_URL = "https://tashif.codes"
POSTHOG_PROXY_HOST = "https://eu.i.posthog.com"
PLACEHOLDER_ORIGIN = "https://your-host"
OG_IMAGE = Path(__file__).with_name("docs_og.png")
OG_IMAGE_SIZE = (1200, 630)

# Vercel drops its cache on every deploy, so it may hold a page for a day.
# Browsers and any CDN in front of Vercel keep it for five minutes, which is
# the longest a deploy can take to show up.
PAGE_HEADERS = {
    "Cache-Control": "public, max-age=300",
    "CDN-Cache-Control": "public, max-age=300",
    "Vercel-CDN-Cache-Control": "public, max-age=86400",
}

# (key, name, link, what it returns). GitHost has no public deployment, so its
# entry links to the source.
SIBLINGS = (
    ("leetcode", "LeetCode Stats API", "https://leetcode-stats.tashif.codes/",
     "solved counts, contest rating, badges and submission heatmaps"),
    ("codeforces", "Codeforces Stats API", "https://codeforces-stats.tashif.codes/",
     "rating history, contests and solved tags"),
    ("codechef", "CodeChef Stats API", "https://codechef-stats.tashif.codes/",
     "rating history, stars and contest results"),
    ("gfg", "GeeksforGeeks Stats API", "https://gfg-stats.tashif.codes/",
     "solved problems by difficulty and daily activity"),
    ("hackerrank", "HackerRank Stats API", "https://hackerrank-stats.tashif.codes/",
     "solved challenges, badges and contest history"),
    ("tuf", "takeUforward Stats API", "https://tuf-stats.tashif.codes/",
     "DSA progress and daily activity"),
    ("github", "GitHub Stats API", "https://github-stats.tashif.codes/",
     "commits, languages, streaks and repositories"),
    ("githost", "GitHost Stats API (source code)", "https://github.com/tashifkhan/GitHost-Stats-API",
     "user stats from Forgejo, Gitea and Codeberg"),
)


@dataclass(frozen=True)
class Param:
    name: str
    type: str
    description: str
    options: tuple[str, ...] = ()
    # What the API uses when the parameter is missing.
    default: Any = None
    minimum: int | None = None
    maximum: int | None = None
    # First value in the playground, when it should differ from the default.
    start: str = ""
    # False keeps a deprecated or risky parameter out of the playground.
    playground: bool = True

    @property
    def default_text(self) -> str:
        if self.default is None:
            return ""
        return str(self.default).lower() if isinstance(self.default, bool) else str(self.default)

    @property
    def full_description(self) -> str:
        text = self.description
        if self.maximum is not None:
            text += f" From {self.minimum} to {self.maximum}."
        elif self.minimum is not None:
            text += f" At least {self.minimum}."
        if self.default is not None:
            text += f" The default is `{self.default_text}`."
        return text


@dataclass(frozen=True)
class Endpoint:
    path: str
    name: str
    description: str
    query: tuple[Param, ...] = ()
    example: Any = None
    # False when the response is the bare payload, without the shared envelope.
    envelope: bool = True
    # Why the playground's Run all skips this endpoint. It still has its own Run button.
    solo: str = ""

    @property
    def is_svg(self) -> bool:
        return self.path.endswith("/svg")


@dataclass(frozen=True)
class Limits:
    ip_requests: int
    handle_requests: int
    window_seconds: int
    unknown_ttl: int
    unknown_ip_requests: int
    unknown_handle_requests: int
    unknown_window_seconds: int
    backoff_base: int
    backoff_max: int
    store_ttl: int
    svg_store_ttl: int
    browser_ttl: int | None = None
    cdn_ttl: int | None = None


@dataclass(frozen=True)
class Section:
    """A service-specific section, placed after the shared one named in ``after``."""

    id: str
    nav: str
    heading: str
    html: str
    after: str
    # Plain-text version for llms.txt.
    llms: str = ""


@dataclass(frozen=True)
class Site:
    key: str
    name: str
    accent: str
    # Public origin without a trailing slash, or None when it is unknown.
    origin: str | None
    repo: str
    param: str
    # What this platform calls an account name: "username" or "handle".
    handle: str
    sample: str
    title: str
    description: str
    lede: str
    about: str
    quickstart: str
    endpoints: tuple[Endpoint, ...]
    card_shows: str
    exclude_what: str
    limits: Limits
    examples_date: str
    platform_owner: str
    sample_query: str = ""
    legacy: tuple[Endpoint, ...] = ()
    legacy_fields: bool = False
    envelope_note: str = ""
    limits_note: str = ""
    # Query parameters that every endpoint accepts.
    common_query: tuple[Param, ...] = ()
    # Other addresses of the landing page. Its canonical URL stays "/".
    aliases: tuple[str, ...] = ()
    sections: tuple[Section, ...] = ()
    playground_fields: str = ""
    logo_html: str = ""
    favicon_svg: str = ""
    analytics: bool = True

    @property
    def api_name(self) -> str:
        return f"{self.name} Stats API"

    @property
    def base(self) -> str:
        """Origin for code samples. The page script swaps in the real one."""
        return self.origin or PLACEHOLDER_ORIGIN

    def url(self, path: str) -> str | None:
        return f"{self.origin}{path}" if self.origin else None

    def sample_path(self, template: str) -> str:
        path = re.sub(r"\{[^}]+\}", self.sample, template)
        return f"{path}?{self.sample_query}" if self.sample_query else path


THEME = Param("theme", "string", "`dark` or `light`.", ("dark", "light"), default="dark")


def heatmap_params(minimum: int | None = None, maximum: int | None = None) -> tuple[Param, ...]:
    return (
        Param("view", "string", "`all`, `last_365` or `year`.", ("all", "last_365", "year"), default="all"),
        Param(
            "year",
            "integer",
            "Calendar year. `view=year` needs it, and setting it alone also selects that year.",
            minimum=minimum,
            maximum=maximum,
        ),
    )


def svg_params(exclude_what: str) -> tuple[Param, ...]:
    return (THEME, Param("exclude", "string", f"Comma-separated {exclude_what} to leave out of the bars."))


def origin_from_env() -> str | None:
    """Public origin set by the operator or by Vercel, never by the request."""
    for name in ("SITE_ORIGIN", "VERCEL_PROJECT_PRODUCTION_URL"):
        host = os.getenv(name, "").strip().rstrip("/").removeprefix("https://").lower()
        if re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}", host):
            return f"https://{host}"
    return None


# Text helpers


def _duration(seconds: int) -> str:
    for size, unit in ((3600, "hour"), (60, "minute")):
        if seconds >= size and seconds % size == 0:
            count = seconds // size
            return f"{count} {unit}" + ("" if count == 1 else "s")
    return f"{seconds} second" + ("" if seconds == 1 else "s")


def _per(seconds: int) -> str:
    text = _duration(seconds)
    return text.removeprefix("1 ")


def code_ticks(text: str) -> str:
    """Escape text and turn `code` into a code element."""
    return re.sub(r"`([^`]+)`", r'<code class="ic">\1</code>', escape(text))


def _example_json(site: Site, endpoint: Endpoint) -> str:
    return json.dumps(endpoint.example, indent=2, ensure_ascii=False)


def _find(site: Site, path: str) -> Endpoint:
    return next(e for e in site.endpoints if e.path == path)


def _origin_span(site: Site) -> str:
    return f"<span data-origin>{escape(site.base)}</span>"


def _code_block(caption: str, code_html: str, small: bool = False) -> str:
    return (
        f'<div class="code{" small" if small else ""}"><div class="cap"><span class="dot"></span>{escape(caption)}'
        f'<button type="button" class="copy" aria-label="Copy {escape(caption)}">Copy</button></div>'
        f'<pre tabindex="0">{code_html}</pre></div>'
    )


# Page pieces


def _json_ld(graph: list[dict]) -> str:
    data = {"@context": "https://schema.org", "@graph": graph}
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    text = text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return f'<script type="application/ld+json">{text}</script>'


def _without_none(data: dict) -> dict:
    return {key: value for key, value in data.items() if value is not None}


def _landing_graph(site: Site) -> list[dict]:
    return [
        _without_none({
            "@type": "WebSite",
            "name": site.api_name,
            "url": site.url("/"),
            "inLanguage": "en",
        }),
        _without_none({
            "@type": "WebAPI",
            "@id": site.url("/#api"),
            "name": site.api_name,
            "description": site.description,
            "url": site.url("/"),
            "documentation": site.url("/"),
            "provider": {"@type": "Person", "name": AUTHOR_NAME, "url": AUTHOR_URL},
        }),
    ]


def _playground_graph(site: Site) -> list[dict]:
    graph = [
        _without_none({
            "@type": "WebApplication",
            "name": f"{site.api_name} playground",
            "description": _playground_description(site),
            "url": site.url("/playground"),
            "applicationCategory": "DeveloperApplication",
            "operatingSystem": "Any",
            "browserRequirements": "Requires JavaScript",
            "isAccessibleForFree": True,
            "author": {"@type": "Person", "name": AUTHOR_NAME, "url": AUTHOR_URL},
        })
    ]
    if site.origin:
        graph.append({
            "@type": "BreadcrumbList",
            "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": site.api_name, "item": site.url("/")},
                {"@type": "ListItem", "position": 2, "name": "Playground", "item": site.url("/playground")},
            ],
        })
    return graph


def _head(site: Site, *, title: str, description: str, path: str, graph: list[dict], css: str) -> str:
    url = site.url(path)
    tags = [
        '<meta charset="utf-8"/>',
        '<meta name="viewport" content="width=device-width, initial-scale=1"/>',
        f"<title>{escape(title)}</title>",
        f'<meta name="description" content="{escape(description)}"/>',
        '<meta name="robots" content="index, follow, max-image-preview:large"/>',
        '<meta name="theme-color" content="#000000"/>',
        '<meta name="color-scheme" content="dark"/>',
        '<link rel="icon" type="image/svg+xml" href="/favicon.svg"/>',
        '<meta property="og:type" content="website"/>',
        '<meta property="og:locale" content="en_US"/>',
        f'<meta property="og:site_name" content="{escape(site.api_name)}"/>',
        f'<meta property="og:title" content="{escape(title)}"/>',
        f'<meta property="og:description" content="{escape(description)}"/>',
        f'<meta name="twitter:title" content="{escape(title)}"/>',
        f'<meta name="twitter:description" content="{escape(description)}"/>',
    ]
    if url:
        tags += [
            f'<link rel="canonical" href="{escape(url)}"/>',
            f'<meta property="og:url" content="{escape(url)}"/>',
        ]
    has_image = bool(url) and OG_IMAGE.is_file()
    if has_image:
        image = escape(f"{site.origin}/og.png")
        alt = escape(f"{site.api_name}, with its public address")
        tags += [
            f'<meta property="og:image" content="{image}"/>',
            '<meta property="og:image:type" content="image/png"/>',
            f'<meta property="og:image:width" content="{OG_IMAGE_SIZE[0]}"/>',
            f'<meta property="og:image:height" content="{OG_IMAGE_SIZE[1]}"/>',
            f'<meta property="og:image:alt" content="{alt}"/>',
            f'<meta name="twitter:image" content="{image}"/>',
            f'<meta name="twitter:image:alt" content="{alt}"/>',
        ]
    tags.append(f'<meta name="twitter:card" content="{"summary_large_image" if has_image else "summary"}"/>')
    tags.append(_json_ld(graph))
    tags.append(f"<style>:root{{--accent:{site.accent}}}{css}</style>")
    return "<head>" + "".join(tags) + "</head>"


def _logo(site: Site) -> str:
    if site.logo_html:
        return site.logo_html
    return f'<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="{LOGO_PATHS[site.key]}"/></svg>'


def _favicon(site: Site) -> str:
    if site.favicon_svg:
        return site.favicon_svg
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        f'<rect width="24" height="24" rx="5" fill="{site.accent}"/>'
        '<g transform="translate(4.5 4.5) scale(0.625)" fill="#050506">'
        f'<path d="{LOGO_PATHS[site.key]}"/></g></svg>'
    )


def _topbar(site: Site, menu: bool) -> str:
    button = (
        '<button class="menu-btn" type="button" aria-label="Open navigation" aria-expanded="false"'
        ' aria-controls="docs-nav">&#9776;</button>'
        if menu
        else ""
    )
    return f"""
<a class="skip" href="#content">Skip to content</a>
<header class="topbar">
{button}
<a class="brand" href="/" aria-label="{escape(site.api_name)} home"><span class="glyph">{_logo(site)}</span><span class="brand-text">{escape(site.name)}<span class="sub">/ API</span></span></a>
<nav class="topnav" aria-label="Main">
<a href="/">Docs</a>
<a href="/docs">OpenAPI</a>
<a href="/redoc">ReDoc</a>
<a class="icon" href="https://github.com/{site.repo}" title="Source code on GitHub" aria-label="{escape(site.api_name)} source code on GitHub">{GITHUB_ICON}</a>
<a class="ct-link" href="{CODETRACE_URL}">{CODETRACE_ICON}CodeTrace</a>
<a class="cta" href="/playground">Try it</a>
</nav>
</header>"""


def _footer(site: Site) -> str:
    return f"""<footer class="foot">
<p>{escape(site.api_name)} is an independent project by <a href="{AUTHOR_URL}">{AUTHOR_NAME}</a>. It is not affiliated with {escape(site.platform_owner)}.</p>
<p><a href="https://github.com/{site.repo}">Source code</a> &middot; <a href="/docs">OpenAPI explorer</a> &middot; <a href="/redoc">ReDoc reference</a> &middot; <a href="/llms.txt">llms.txt</a></p>
</footer>"""


def _param_table(title: str, rows: list[tuple[str, str, bool, str]], level: str = "h4") -> str:
    body = "".join(
        f"<tr><td><code>{escape(name)}</code></td><td>{escape(kind)}</td>"
        f'<td><span class="{"req" if required else "opt"}">{"required" if required else "optional"}</span></td>'
        f"<td>{code_ticks(description)}</td></tr>"
        for name, kind, required, description in rows
    )
    return (
        f'<{level} class="ep-sub">{title}</{level}><table class="ptable"><thead><tr><th scope="col">Name</th>'
        '<th scope="col">Type</th><th scope="col">Needed</th><th scope="col">Description</th></tr></thead>'
        f"<tbody>{body}</tbody></table>"
    )


def _query_rows(params: tuple[Param, ...]) -> list[tuple[str, str, bool, str]]:
    return [(q.name, q.type, False, q.full_description) for q in params]


def _path_params(site: Site, endpoint: Endpoint) -> list[tuple[str, str, bool, str]]:
    described = {
        "userids": f"{site.name} {site.handle}s separated by semicolons or commas.",
        "owner": "Account that owns the repository.",
        "repo": "Repository name.",
    }
    return [
        (name, "string", True, described.get(name, f"The {site.name} {site.handle} to look up."))
        for name in re.findall(r"\{([^}]+)\}", endpoint.path)
    ]


def _endpoint_html(site: Site, endpoint: Endpoint, number: int, group: str) -> str:
    parts = [f'<p class="ep-note">{code_ticks(endpoint.description)}</p>']
    path_params = _path_params(site, endpoint)
    if path_params:
        parts.append(_param_table("Path parameters", path_params))
    if endpoint.query:
        parts.append(_param_table("Query parameters", _query_rows(endpoint.query)))
    if endpoint.is_svg:
        parts.append(
            '<h4 class="ep-sub">Response</h4><p class="ep-note">An <code class="ic">image/svg+xml</code> image, not JSON. '
            '<a class="link" href="#readme-card">Add it to a README</a> or <a class="link" href="/playground">preview it in the playground</a>.</p>'
        )
    elif endpoint.example is not None:
        parts.append('<h4 class="ep-sub">Example response</h4>')
        parts.append(_code_block("application/json", escape(_example_json(site, endpoint), quote=False), small=True))
    else:
        parts.append(
            '<p class="ep-note"><a class="link" href="/playground">Run it in the playground</a> to see a response.</p>'
        )
    body_id = f"{group}-{number}"
    return (
        f'<div class="ep"><h3 class="ep-h"><button type="button" class="ep-head" aria-expanded="false" aria-controls="{body_id}">'
        f'<span class="verb">GET</span><code class="ep-path">{escape(endpoint.path)}</code>'
        f'<span class="ep-desc">{escape(endpoint.name)}</span><span class="chev" aria-hidden="true">&rsaquo;</span></button></h3>'
        f'<div class="ep-body" id="{body_id}">{"".join(parts)}</div></div>'
    )


def _endpoints_html(site: Site, endpoints: tuple[Endpoint, ...], group: str) -> str:
    rows = "".join(_endpoint_html(site, e, i, group) for i, e in enumerate(endpoints, 1))
    return f'<div class="eps">{rows}</div><p class="eps-empty" hidden>No endpoint in this list matches the search.</p>'


# Landing page sections


def _quickstart_section(site: Site) -> str:
    path = escape(site.sample_path(site.quickstart))
    origin = _origin_span(site)
    curl = f'curl "{origin}{path}"'
    python = f'import requests\n\nurl = "{origin}{path}"\ndata = requests.get(url, timeout=30).json()["data"]\nprint(data)'
    script = f'const url = "{origin}{path}";\nconst {{ data }} = await (await fetch(url)).json();\nconsole.log(data);'
    return (
        f"<p>Put a {escape(site.name)} {site.handle} in the path and send a GET request. You do not need an API key or an account. "
        f'This request calls <code class="ic">{escape(site.quickstart)}</code> for <code class="ic">{escape(site.sample)}</code>.</p>'
        + _code_block("curl", curl)
        + _code_block("Python", python)
        + _code_block("JavaScript", script)
        + f'<p>You can also <a class="link" href="/playground">run every endpoint in the playground</a> or open <a class="link" href="{path}" rel="nofollow">this response as raw JSON</a>.</p>'
    )


def _envelope_lines(site: Site) -> list[str]:
    """Plain-text facts about response shapes, for the page and llms.txt."""
    json_endpoints = [e for e in site.endpoints + site.legacy if not e.is_svg]
    bare = [e.path for e in json_endpoints if not e.envelope]
    total = len(json_endpoints)
    lines = [
        f"{f'{total - len(bare)} of the {total} JSON endpoints' if bare else 'All JSON endpoints'} put the payload in `data`, "
        "next to `status`, `message`, `platform`, `username` and `cached`. The other stats APIs listed here use the same fields."
    ]
    if bare:
        lines.append(f"The other {len(bare)} return the payload on its own, without `data`: {', '.join(f'`{path}`' for path in bare)}.")
    if site.envelope_note:
        lines.append(site.envelope_note)
    if site.legacy_fields:
        lines.append(
            "Some responses also carry older top-level fields for existing clients. The examples leave them out. "
            "Read `data` in new code."
        )
    lines.append(
        f"JSON errors give the reason in `message` or `detail`. An unknown {site.handle} normally returns 404. "
        "The SVG endpoint can return an error as an image, so check the status code."
    )
    return lines


def _response_section(site: Site) -> str:
    first, *rest = [f"<p>{code_ticks(line)}</p>" for line in _envelope_lines(site)]
    example = escape(_example_json(site, _find(site, site.quickstart)), quote=False)
    return first + _code_block("200 OK, application/json", example) + "".join(rest)


def _endpoints_section(site: Site) -> str:
    common = ""
    if site.common_query:
        common = _param_table("Query parameters for every endpoint", _query_rows(site.common_query), level="h3")
    return (
        f"<p>All {len(site.endpoints)} endpoints accept GET requests. Open one to see its parameters. "
        f"The example responses are real ones from {escape(site.examples_date)}, with long lists cut to one or two items.</p>"
        + common
        + _endpoints_html(site, site.endpoints, "endpoint")
    )


def _card_section(site: Site) -> str:
    template = next(e.path for e in site.endpoints if e.is_svg)
    path = site.sample_path(template)
    joiner = "&" if "?" in path else "?"
    origin = _origin_span(site)
    alt = f"{site.name} stats for {site.sample}"
    markdown = f"![{escape(alt)}]({origin}{escape(path)})"
    light = escape(escape(f"{path}{joiner}theme=light"))
    dark = escape(escape(f"{path}{joiner}theme=dark"))
    picture = (
        "&lt;picture&gt;\n"
        f'  &lt;source media="(prefers-color-scheme: light)" srcset="{origin}{light}"&gt;\n'
        f'  &lt;img alt="{escape(alt)}" src="{origin}{dark}"&gt;\n'
        "&lt;/picture&gt;"
    )
    return (
        f'<p><code class="ic">{escape(template)}</code> returns an SVG card with {escape(site.card_shows)}. '
        f"Paste this into a README and replace <code class=\"ic\">{escape(site.sample)}</code> with your {site.handle}.</p>"
        + _code_block("Markdown", markdown)
        + "<p>To follow the reader's light or dark theme on GitHub, use a picture element.</p>"
        + _code_block("HTML", picture)
        + f'<p>Add <code class="ic">exclude</code> with a comma-separated list to leave {escape(site.exclude_what)} out of the bars. '
        f"A deployment with Redis stores each card for {_duration(site.limits.svg_store_ttl)}, so new activity can take that long to appear.</p>"
    )


def _limit_lines(site: Site) -> list[str]:
    """Plain-text facts about limits and caching, read from the service settings."""
    limits = site.limits
    lines = [
        "Rate limits, stored responses and the `X-Cache` header need Redis. A deployment without Redis has none of them."
        + (f" {site.limits_note}" if site.limits_note else ""),
        f"Each IP address can make {limits.ip_requests} requests per {_per(limits.window_seconds)}, and each {site.handle} "
        f"can be requested {limits.handle_requests} times per {_per(limits.window_seconds)}. Stored responses do not count.",
        "Above a limit the API returns status 429 with a `Retry-After` header. The wait starts at "
        f"{_duration(limits.backoff_base)} and doubles with each further violation, up to {_duration(limits.backoff_max)}.",
        f"The API remembers an unknown {site.handle} for {_duration(limits.unknown_ttl)}. Requests for it get a 404 and count against "
        f"separate limits: {limits.unknown_ip_requests} per {_per(limits.unknown_window_seconds)} for each IP address, and "
        f"{limits.unknown_handle_requests} per {_per(limits.unknown_window_seconds)} for each {site.handle}, from all callers together.",
        f"The API can store a complete JSON response for up to {_duration(limits.store_ttl)} and an SVG card for {_duration(limits.svg_store_ttl)}.",
    ]
    if limits.browser_ttl and limits.cdn_ttl:
        lines.append(
            f"Browsers may reuse a stored response for {_duration(limits.browser_ttl)} and the CDN for {_duration(limits.cdn_ttl)}."
        )
    lines.append(
        "The `X-Cache` response header is `HIT` for a stored response, `MISS` for new data and `NEGATIVE-HIT` for a "
        f"remembered unknown {site.handle}."
    )
    return lines


def _limits_section(site: Site) -> str:
    return "<ul>" + "".join(f"<li>{code_ticks(line)}</li>" for line in _limit_lines(site)) + "</ul>"


def _legacy_section(site: Site) -> str:
    return (
        "<p>These paths keep working for existing clients. The OpenAPI schema marks them as deprecated.</p>"
        + _endpoints_html(site, site.legacy, "legacy-endpoint")
    )


def _related_section(site: Site) -> str:
    items = "".join(
        f'<li><a class="link" href="{url}">{escape(name)}</a> returns {escape(what)}.</li>'
        for key, name, url, what in SIBLINGS
        if key != site.key
    )
    return (
        "<p>Each platform has its own service with the same response format.</p>"
        f"<ul>{items}</ul>"
        f'<p><a class="link" href="{CODETRACE_URL}">CodeTrace</a> shows the profiles from these platforms in one place.</p>'
    )


def _sections(site: Site) -> list[tuple[str, str, str, str]]:
    """(id, navigation label, heading, html) in page order."""
    shared = [
        ("quickstart", "Quickstart", f"Get {site.name} stats with one request", _quickstart_section(site)),
        ("response", "Response format", "Response format", _response_section(site)),
        ("endpoints", "Endpoints", f"{site.name} API endpoints", _endpoints_section(site)),
        ("readme-card", "README card", f"Add a {site.name} stats card to your README", _card_section(site)),
        ("limits", "Limits and caching", "Rate limits and caching", _limits_section(site)),
    ]
    if site.legacy:
        shared.append(("legacy", "Older paths", "Older paths", _legacy_section(site)))
    shared.append(("related", "Other platforms", "Stats APIs for other platforms", _related_section(site)))
    ordered = []
    for section in shared:
        ordered.append(section)
        ordered += [(s.id, s.nav, s.heading, s.html) for s in site.sections if s.after == section[0]]
    return ordered


def render_landing(site: Site) -> str:
    sections = _sections(site)
    links = "".join(f'<a href="#{sid}" data-nav>{escape(nav)}</a>' for sid, nav, _, _ in sections)
    toc = "".join(f'<a href="#{sid}" data-toc>{escape(nav)}</a>' for sid, nav, _, _ in sections)
    body = "".join(
        f'<section class="section" id="{sid}" aria-labelledby="{sid}-title"><div class="section-head">'
        f'<span class="step" aria-hidden="true">{number}</span><h2 id="{sid}-title">{escape(heading)}</h2></div>{html}</section>'
        for number, (sid, _, heading, html) in enumerate(sections, 1)
    )
    page = f"""{_topbar(site, menu=True)}
<div class="nav-scrim" id="nav-scrim"></div>
<div class="wrap">
<aside class="side" id="docs-nav">
<div class="search">{SEARCH_SVG}<input type="search" placeholder="Search endpoints" aria-label="Search endpoints, parameters and sections"/></div>
<p class="search-status" role="status"></p>
<nav class="search-results" aria-label="Matching endpoints" hidden></nav>
<nav aria-label="Documentation">
<div class="navgroup"><p class="navhead">On this page</p><a href="#introduction" data-nav>Introduction</a>{links}</div>
<div class="navgroup"><p class="navhead">Tools</p><a href="/playground">Playground</a><a href="/docs">OpenAPI explorer</a><a href="/redoc">ReDoc reference</a><a href="https://github.com/{site.repo}">Source code</a><a href="{CODETRACE_URL}">CodeTrace</a></div>
</nav>
</aside>
<main class="doc" id="content">
<section id="introduction" aria-labelledby="page-title">
<p class="eyebrow">REST API &middot; {escape(site.name)}</p>
<h1 class="title" id="page-title">{escape(site.api_name)}</h1>
<p class="lede">{code_ticks(site.lede)}</p>
<p class="lede">{code_ticks(site.about)}</p>
<div class="metarow"><span class="chip">REST</span><span class="chip">JSON and SVG</span><span class="chip">Free</span><span class="chip">No API key</span></div>
</section>
<div class="steps">{body}</div>
{_footer(site)}
</main>
<aside class="toc"><nav aria-label="On this page"><p class="navhead">On this page</p><a href="#introduction" data-toc>Introduction</a>{toc}</nav></aside>
</div>"""
    head = _head(
        site, title=site.title, description=site.description, path="/", graph=_landing_graph(site), css=BASE_CSS
    )
    scripts = f"<script>{DOCS_JS}</script>" + (f"<script>{POSTHOG_JS}</script>" if site.analytics else "")
    return f'<!doctype html><html lang="en">{head}<body>{page}{scripts}</body></html>'


# Playground


def _playground_title(site: Site) -> str:
    return f"{site.name} API playground: run live requests"


def _playground_description(site: Site) -> str:
    return (
        f"Run {site.api_name} endpoints in your browser. Enter a {site.handle} to see the JSON, "
        "the status code, the response time and the SVG card."
    )


def _playground_control(param: Param) -> str:
    name = escape(param.name)
    attributes = f'class="pg-q" data-q="{name}" data-default="{escape(param.default_text)}" aria-label="{name}"'
    options = param.options or (("true", "false") if param.type == "boolean" else ())
    if options:
        start = param.start or param.default_text
        items = "".join(
            f'<option value="{escape(o)}"{" selected" if o == start else ""}>{escape(o)}</option>' for o in options
        )
        control = f"<select {attributes}>{items}</select>"
    elif param.type == "integer":
        limits = "".join(
            f' {key}="{value}"' for key, value in (("min", param.minimum), ("max", param.maximum)) if value is not None
        )
        control = f'<input {attributes} type="number"{limits} placeholder="{escape(param.default_text)}"/>'
    else:
        control = f'<input {attributes} type="text"/>'
    return f'<div class="pg-svg-field"><label>{name}</label>{control}</div>'


def _playground_row(endpoint: Endpoint, body_id: str) -> str:
    # The username field fills the first path value. Each other one gets a field here.
    extra = re.findall(r"\{([^}]+)\}", endpoint.path)[1:]
    fields = "".join(
        f'<div class="pg-svg-field"><label>{name}</label><input class="pg-p" data-p="{name}" type="text" aria-label="{name}"/></div>'
        for name in extra
    ) + "".join(_playground_control(q) for q in endpoint.query if q.playground)
    controls = ""
    if fields or endpoint.solo:
        controls = (
            '<div class="pg-ep-qparams">'
            + (f'<p class="pg-ep-qparams-lbl">Parameters</p><div class="pg-svg-controls" style="margin:0">{fields}</div>' if fields else "")
            + (f'<p class="pg-ep-qhint">Run all skips this endpoint. {code_ticks(endpoint.solo)}</p>' if endpoint.solo else "")
            + "</div>"
        )
    attributes = (' data-svg="1"' if endpoint.is_svg else "") + (" data-solo" if endpoint.solo else "")
    path = escape(endpoint.path)
    return (
        f'<div class="ep" data-path="{path}"{attributes}><div class="pg-row">'
        f'<h3 class="ep-h"><button type="button" class="ep-head" aria-expanded="false" aria-controls="{body_id}">'
        f'<span class="verb">GET</span><code class="ep-path">{path}</code><span class="ep-desc">{escape(endpoint.name)}</span>'
        '<span class="chev" aria-hidden="true">&rsaquo;</span></button></h3>'
        f'<span class="pg-status"></span><button type="button" class="pg-run-btn" aria-label="Run {path}">Run</button></div>'
        f'<div class="ep-body" id="{body_id}">{controls}<pre class="pg-ep-resp"><span class="pg-placeholder">'
        f'Run this endpoint to see its {"SVG card" if endpoint.is_svg else "response"}.</span></pre></div></div>'
    )


def _playground_rows(endpoints: tuple[Endpoint, ...], group: str) -> str:
    return "".join(_playground_row(e, f"{group}-{i}") for i, e in enumerate(endpoints, 1))


def render_playground(site: Site) -> str:
    legacy = ""
    if site.legacy:
        legacy = (
            f'<div class="pg-group-label"><h2>Older paths ({len(site.legacy)})</h2>'
            '<button type="button" class="pg-legacy-toggle" aria-expanded="false" aria-controls="older-paths">Show or hide<span class="chev" aria-hidden="true">&rsaquo;</span></button></div>'
            f'<div class="eps pg-legacy-list" id="older-paths">{_playground_rows(site.legacy, "older-path")}</div>'
        )
    sample = escape(site.sample_path(site.quickstart))
    page = f"""{_topbar(site, menu=False)}
<main class="pg-main" id="content">
<nav class="crumbs" aria-label="Breadcrumb"><a href="/">{escape(site.api_name)}</a> / <span aria-current="page">Playground</span></nav>
<h1 class="pg-h1">Try the {escape(site.api_name)}</h1>
<p class="pg-sub">Enter a {escape(site.name)} {site.handle} and run an endpoint. Your browser calls this API directly and shows the status, the response time and the body.</p>
<div class="pg-bar">
<form class="pg-form" autocomplete="off">
<div class="pg-bar-row">
<div class="pg-input-wrap">
<span class="pg-input-icon">{SEARCH_SVG}</span>
<input class="pg-input" type="text" placeholder="{escape(site.name)} {site.handle}, e.g. {escape(site.sample)}" aria-label="{escape(site.name)} {site.handle}"/>
<button type="button" class="pg-input-clear" aria-label="Clear {site.handle}" tabindex="-1">&times;</button>
<div class="pg-recent"></div>
</div>
<button class="pg-btn pg-runall" type="submit">{SEARCH_SVG}Run all</button>
</div>
{site.playground_fields}
<div class="pg-progress"><div class="pg-progress-bar"></div></div>
</form>
<p class="pg-hint">Need raw JSON? Open <a class="link" href="{sample}" rel="nofollow">{sample}</a>. The <a class="link" href="/#endpoints">endpoint reference</a> explains each parameter.</p>
</div>
<div class="pg-group-label"><h2>Endpoints ({len(site.endpoints)})</h2></div>
<div class="eps pg-canonical-list">{_playground_rows(site.endpoints, "endpoint")}</div>
{legacy}
{_footer(site)}
</main>"""
    head = _head(
        site,
        title=_playground_title(site),
        description=_playground_description(site),
        path="/playground",
        graph=_playground_graph(site),
        css=BASE_CSS + PLAYGROUND_CSS,
    )
    script = f"var PLATFORM_KEY={json.dumps(site.key)};{PLAYGROUND_JS}"
    return f'<!doctype html><html lang="en">{head}<body>{page}<script>{script}</script></body></html>'


# Crawler files


def render_robots(site: Site) -> str:
    lines = [
        "# The docs pages are open to crawlers. Paths below a username are live API",
        "# responses, and each uncached one costs a request to the source platform.",
        "User-agent: *",
        "Disallow: /*/",
    ]
    if site.origin:
        lines += ["", f"Sitemap: {site.url('/sitemap.xml')}"]
    return "\n".join(lines) + "\n"


def render_sitemap(site: Site) -> str:
    urls = "".join(f"  <url><loc>{escape(site.url(path) or '')}</loc></url>\n" for path in ("/", "/playground"))
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}</urlset>\n'
    )


def render_llms(site: Site) -> str:
    base = site.base

    def params(query: tuple[Param, ...], indent: str = "") -> list[str]:
        return [f"{indent}- `{q.name}` ({q.type}): {q.full_description}" for q in query]

    def entry(endpoint: Endpoint) -> str:
        rows = [f"- `GET {endpoint.path}`: {endpoint.description}", *params(endpoint.query, "  ")]
        return "\n".join(rows)

    lines = [
        f"# {site.api_name}",
        "",
        f"> {site.description}",
        "",
        site.about,
        "",
        f"Base URL: {base}" if site.origin else "Base URL: the origin that serves this file",
        "",
        f"Example: `GET {base}{site.sample_path(site.quickstart)}`",
        "",
        "No API key is needed.",
        "",
    ]
    for section in site.sections:
        if section.llms:
            lines += [f"## {section.heading}", "", section.llms, ""]
    lines += ["## Endpoints", ""]
    if site.common_query:
        lines += ["Every endpoint accepts these query parameters:", "", *params(site.common_query), ""]
    lines += [
        *[entry(e) for e in site.endpoints],
        "",
        "## Response format",
        "",
        *[f"- {line}" for line in _envelope_lines(site)],
    ]
    if site.legacy:
        lines += ["", "## Older paths", "", *[entry(e) for e in site.legacy]]
    lines += [
        "",
        "## Rate limits and caching",
        "",
        *[f"- {line}" for line in _limit_lines(site)],
        "",
        "## Docs",
        "",
        f"- [Documentation]({base}/): parameters, example responses and the README card",
        f"- [Playground]({base}/playground): run requests in a browser",
        f"- [OpenAPI schema]({base}/openapi.json): machine-readable description",
        f"- [Source code](https://github.com/{site.repo})",
        "",
        "## Other platforms",
        "",
        *[f"- [{name}]({url}): {what}" for key, name, url, what in SIBLINGS if key != site.key],
    ]
    return "\n".join(lines) + "\n"


# Routes


class _GeneratedDocs:
    """Add cache and noindex headers around one FastAPI docs route."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Robots-Tag"] = "noindex"
                if message["status"] == 200:
                    headers.update(PAGE_HEADERS)
            await send(message)

        await self.app(scope, receive, send_with_headers)


def add_docs_headers(app: FastAPI) -> None:
    """Cache Swagger UI, ReDoc and the OpenAPI schema, and keep them out of search.

    They repeat the landing page without readable HTML. They stay crawlable,
    because a crawler must fetch a page to see the noindex header.
    """
    for route in app.routes:
        if getattr(route, "path", None) in {"/docs", "/redoc", "/openapi.json"}:
            route.app = _GeneratedDocs(route.app)


async def posthog_proxy(path: str, request: Request) -> Response:
    headers = {
        key: value
        for key, value in request.headers.items()
        if key.lower() not in {"host", "content-length"}
    }
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
        upstream = await client.request(
            request.method,
            f"{POSTHOG_PROXY_HOST}/{path}",
            params=request.query_params,
            content=await request.body(),
            headers=headers,
        )
    response_headers = {
        key: value
        for key, value in upstream.headers.items()
        if key.lower() not in {"connection", "content-encoding", "transfer-encoding"}
    }
    return Response(content=upstream.content, status_code=upstream.status_code, headers=response_headers)


def build_docs_router(site: Site) -> APIRouter:
    router = APIRouter(tags=["Documentation"])

    def serve(path: str, make: Callable[[], Response]) -> None:
        async def endpoint() -> Response:
            return make()

        # HEAD is explicit because FastAPI, unlike Starlette, does not add it to GET routes.
        router.add_api_route(path, endpoint, methods=["GET", "HEAD"], include_in_schema=False)

    if site.analytics:
        router.add_api_route(
            "/ph/{path:path}",
            posthog_proxy,
            methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            include_in_schema=False,
        )

    landing, playground = render_landing(site), render_playground(site)
    robots, llms, favicon = render_robots(site), render_llms(site), _favicon(site)
    for path in ("/", *site.aliases):
        serve(path, lambda: HTMLResponse(landing, headers=PAGE_HEADERS))
    serve("/playground", lambda: HTMLResponse(playground, headers=PAGE_HEADERS))
    serve("/robots.txt", lambda: PlainTextResponse(robots, headers=PAGE_HEADERS))
    serve("/llms.txt", lambda: PlainTextResponse(llms, headers=PAGE_HEADERS))
    for path in ("/favicon.svg", "/favicon.ico"):
        serve(path, lambda: Response(favicon, media_type="image/svg+xml", headers=PAGE_HEADERS))

    # Both answers are explicit, so a missing file never falls through to /{username}.
    missing = {"Cache-Control": "no-store"}
    if site.origin:
        sitemap = render_sitemap(site)
        serve("/sitemap.xml", lambda: Response(sitemap, media_type="application/xml", headers=PAGE_HEADERS))
    else:
        serve("/sitemap.xml", lambda: PlainTextResponse("Set SITE_ORIGIN to serve a sitemap.\n", 404, headers=missing))
    if OG_IMAGE.is_file():
        image = OG_IMAGE.read_bytes()
        serve("/og.png", lambda: Response(image, media_type="image/png", headers=PAGE_HEADERS))
    else:
        serve("/og.png", lambda: PlainTextResponse("No image.\n", 404, headers=missing))
    return router
