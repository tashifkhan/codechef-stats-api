"""Docs page settings for the CodeChef service.

Only values that differ per service belong here. Rendering and routes live in
``routes/docs_shared.py``, which is byte-identical in every stats API repository.
"""

from fastapi.responses import HTMLResponse

from core.cache_control import BROWSER_MAX_AGE_SECONDS, CDN_MAX_AGE_SECONDS
from core.config import settings as limits
from routes.docs_shared import (
    PAGE_HEADERS,
    Endpoint,
    Limits,
    Site,
    build_docs_router,
    heatmap_params,
    render_landing,
    svg_params,
)
from services.stats_svg import SVG_CACHE_SECONDS

# Real responses from 26 December 2026, with long lists cut short.
EXAMPLES = {
    "/{handle}": {
        "status": "success",
        "message": "retrieved",
        "platform": "codechef",
        "username": "tourist",
        "cached": False,
        "data": {
            "totalSolved": 632,
            "totalActiveDays": 0,
            "totalContests": 102,
            "currentRating": 3355.0,
            "maxRating": 3445.0,
            "rank": "7★",
            "badgesCount": 0,
        },
    },
    "/{handle}/profile": {
        "status": "success",
        "message": "retrieved",
        "platform": "codechef",
        "username": "tourist",
        "cached": False,
        "data": {
            "displayName": "Gennady Korotkevich",
            "username": "tourist",
            "avatar": "https://cdn.codechef.com/sites/all/themes/abessive/images/user_default_thumb.jpg",
            "country": "Belarus",
            "countryFlag": "https://cdn.codechef.com/download/flags/24/by.png",
            "institution": None,
            "company": None,
            "bio": None,
            "websites": [],
            "social": {"github": None, "twitter": None, "linkedin": None},
            "verified": False,
        },
    },
    "/{handle}/stats": {
        "status": "success",
        "message": "retrieved",
        "platform": "codechef",
        "username": "tourist",
        "cached": False,
        "data": {
            "totalSolved": 632,
            "totalQuestions": None,
            "acceptanceRate": None,
            "byDifficulty": {},
            "topicAnalysis": [
                {"topic": "Mathematics", "count": 1},
                {"topic": "Matrices", "count": 1},
                {"topic": "Sequences and Progression", "count": 1},
            ],
        },
    },
    "/{handle}/topics": {
        "status": "success",
        "message": "retrieved",
        "platform": "codechef",
        "username": "tourist",
        "cached": False,
        "data": [
            {"topic": "Mathematics", "count": 1},
            {"topic": "Matrices", "count": 1},
            {"topic": "Sequences and Progression", "count": 1},
        ],
    },
    "/{handle}/contests": {
        "status": "success",
        "message": "retrieved",
        "platform": "codechef",
        "username": "tourist",
        "cached": False,
        "data": {
            "count": 102,
            "rating": 3355.0,
            "maxRating": 3445.0,
            "rank": "7★",
            "globalRanking": None,
            "topPercentage": None,
            "history": [
                {
                    "name": "January 2010 (Contest XII)",
                    "date": "2010-01-15",
                    "timestamp": 1263513600,
                    "rating": 1396.0,
                    "ranking": 152,
                    "problemsSolved": None,
                    "totalProblems": None,
                },
            ],
        },
    },
    "/{handle}/rating": {
        "status": "success",
        "message": "retrieved",
        "platform": "codechef",
        "username": "tourist",
        "cached": False,
        "data": {
            "current": 3355.0,
            "max": 3445.0,
            "history": [{"timestamp": 1263513600, "rating": 1396.0, "contestName": "January 2010 (Contest XII)"}],
        },
    },
    "/{handle}/heatmap": {
        "status": "success",
        "message": "retrieved",
        "platform": "codechef",
        "username": "uwi",
        "cached": False,
        "data": {
            "totalSubmissions": 1,
            "totalActiveDays": 1,
            "currentStreak": 0,
            "longestStreak": 1,
            "maxDailySubmissions": 1,
            "firstActiveDate": "2025-03-09",
            "lastActiveDate": "2025-03-09",
            "dailyContributions": [{"date": "2025-03-09", "count": 1, "level": 4}],
            "yearlyContributions": [{"year": 2025, "totalSubmissions": 1, "activeDays": 1}],
            "availableYears": [2026, 2025],
            "view": "all",
            "year": None,
            "startDate": "2025-03-09",
            "endDate": "2025-03-09",
        },
    },
    "/{handle}/badges": {
        "status": "success",
        "message": "retrieved",
        "platform": "codechef",
        "username": "tourist",
        "cached": False,
        "data": {"count": 0, "active": None, "list": []},
    },
}

SITE = Site(
    key="codechef",
    name="CodeChef",
    accent="#c98a5e",
    origin="https://codechef-stats.tashif.codes",
    repo="tashifkhan/codechef-stats-api",
    param="handle",
    handle="handle",
    sample="tourist",
    title="CodeChef Stats API: rating, stars and contest history",
    description=(
        "Free REST API for public CodeChef profiles. Get rating history, star rank, contest results "
        "and solved counts as JSON, or an SVG stats card for a README."
    ),
    lede=(
        "Look up any public CodeChef handle over REST. You get the current and highest rating, the "
        "star rank, every rated contest and the number of problems solved."
    ),
    about=(
        "CodeChef has no public API for profiles, so this service reads the public profile page and "
        "returns it as JSON."
    ),
    quickstart="/{handle}",
    platform_owner="CodeChef",
    card_shows="the total solved count and the top topics",
    exclude_what="topics",
    examples_date="26 December 2026",
    limits=Limits(
        ip_requests=limits.rate_limit_ip_requests,
        handle_requests=limits.rate_limit_handle_requests,
        window_seconds=limits.rate_limit_window_seconds,
        unknown_ttl=limits.invalid_user_cache_ttl_seconds,
        unknown_ip_requests=limits.invalid_rate_limit_ip_requests,
        unknown_handle_requests=limits.invalid_rate_limit_handle_requests,
        unknown_window_seconds=limits.invalid_rate_limit_window_seconds,
        backoff_base=limits.rate_limit_backoff_base_seconds,
        backoff_max=limits.rate_limit_backoff_max_seconds,
        store_ttl=limits.api_cache_ttl_seconds,
        svg_store_ttl=SVG_CACHE_SECONDS,
        browser_ttl=BROWSER_MAX_AGE_SECONDS,
        cdn_ttl=CDN_MAX_AGE_SECONDS,
    ),
    endpoints=(
        Endpoint(
            "/{handle}",
            "Summary",
            (
                "Solved count, active days, rated contests, current and highest rating, and star rank "
                "in one response."
            ),
            example=EXAMPLES["/{handle}"],
        ),
        Endpoint(
            "/{handle}/profile",
            "Profile",
            "Display name, avatar, country and flag, institution and social links.",
            example=EXAMPLES["/{handle}/profile"],
        ),
        Endpoint(
            "/{handle}/stats",
            "Solved problems",
            (
                "Total problems solved and solved counts per topic. CodeChef profiles have no "
                "difficulty split, so `byDifficulty` is empty."
            ),
            example=EXAMPLES["/{handle}/stats"],
        ),
        Endpoint(
            "/{handle}/stats/svg",
            "SVG stats card",
            "The solved count and top topics drawn as an image for a README.",
            query=svg_params("topics"),
        ),
        Endpoint(
            "/{handle}/topics",
            "Topic counts",
            "Topics shown on the profile with a count for each.",
            example=EXAMPLES["/{handle}/topics"],
        ),
        Endpoint(
            "/{handle}/contests",
            "Contest history",
            "Every rated contest with its name, date, rating and ranking.",
            example=EXAMPLES["/{handle}/contests"],
        ),
        Endpoint(
            "/{handle}/rating",
            "Rating history",
            "Current and highest rating with one point per rated contest.",
            example=EXAMPLES["/{handle}/rating"],
        ),
        Endpoint(
            "/{handle}/heatmap",
            "Submission heatmap",
            (
                "Submissions per day with a level from 0 to 4, streaks, active days and yearly "
                "totals."
            ),
            query=heatmap_params(),
            example=EXAMPLES["/{handle}/heatmap"],
        ),
        Endpoint(
            "/{handle}/badges",
            "Badges",
            (
                "Always an empty list, because the service does not read badges from CodeChef. The "
                "path exists so one client can call the same routes on every platform."
            ),
            example=EXAMPLES["/{handle}/badges"],
        ),
    ),
    legacy=(
        Endpoint(
            "/profile/{handle}",
            "Profile, old path",
            "Use `/{handle}/profile` in new code.",
        ),
        Endpoint(
            "/heatmap/{handle}",
            "Heatmap, old path",
            "Use `/{handle}/heatmap` in new code.",
            query=heatmap_params(),
        ),
        Endpoint(
            "/rating/{handle}",
            "Rating, old path",
            "Use `/{handle}/rating` in new code.",
        ),
    ),
)

router = build_docs_router(SITE)
docs_router = router


@router.api_route("/dashboard", methods=["GET", "HEAD"], include_in_schema=False)
async def dashboard() -> HTMLResponse:
    """Old address of the docs page. Its canonical URL is ``/``."""
    return HTMLResponse(render_landing(SITE), headers=PAGE_HEADERS)
