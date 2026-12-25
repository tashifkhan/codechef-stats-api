# CodeChef Stats API

FastAPI REST API for scraping public CodeChef profile data.

The service serves these pages on [codechef-stats.tashif.codes](https://codechef-stats.tashif.codes/):

- `/`: endpoints, parameters, example responses, the README card, rate limits and caching
- `/playground`: run any endpoint in the browser
- `/docs`, `/redoc` and `/openapi.json`: generated from the code, and marked `noindex`
- `/robots.txt`, `/sitemap.xml` and `/llms.txt`: for crawlers and language models

Edit the text in `routes/docs.py`. `routes/docs_shared.py`, `routes/docs_assets.py` and
`tests/test_docs_seo.py` are byte-identical in every stats API repository.

`/dashboard` is an old address of `/`.

## Structure

- `core/` shared configuration
- `core/cache.py` in-memory TTL response cache
- `core/rate_limit.py` in-memory request limiter
- `models/` response models
- `routes/profile.py` profile info route
- `routes/heatmap.py` heatmap data route
- `routes/rating.py` rating history route
- `services/profile.py` profile scraping and normalization
- `services/heatmap.py` heatmap data service
- `services/rating.py` rating history service
- `main.py` FastAPI entrypoint

## Run

```bash
uv sync
uv run uvicorn main:app --reload
```

Run tests:

```bash
uv run pytest
```

## Endpoint

```http
GET /profile/{handle}
```

```http
GET /
```

```http
GET /heatmap/{handle}
```

Heatmap query options:

```http
GET /heatmap/{handle}?view=last_365
GET /heatmap/{handle}?view=year&year=2025
GET /heatmap/{handle}?view=all
```

```http
GET /rating/{handle}
```

```http
GET /dashboard
```

## Behavior

- upstream CodeChef fetches are cached in memory
- API routes are rate-limited per client IP
