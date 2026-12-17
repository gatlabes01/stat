"""
Run after Cloudflare Pages deploy: IndexNow + sitemap ping for fresh URLs from publish.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path


def _app_root() -> Path:
    return Path(__file__).resolve().parent.parent


ROOT = _app_root()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import SETTINGS  # noqa: E402
from app.crawl_priority import run_index_surge  # noqa: E402
from app.seo_ping import notify_instant_news_release  # noqa: E402
from app.static_export import _abs_url as news_abs  # noqa: E402
from app.trending_export import _abs_url as trend_abs  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("post_deploy_pulse")


def main() -> int:
    repo = Path(SETTINGS.repo_root).resolve()
    pulse_path = repo / ".detailz-pulse.json"
    if not pulse_path.is_file():
        log.info("No pulse file; running index surge only")
        log.info("%s", run_index_surge(repo))
        return 0

    data = json.loads(pulse_path.read_text(encoding="utf-8"))
    kind = (data.get("kind") or "").lower()
    slugs = [str(s) for s in (data.get("fresh_slugs") or []) if s]
    repo_root = Path(data.get("repo_root") or repo)

    instant: dict = {"skipped": True}
    if slugs and SETTINGS.indexnow_key:
        if kind == "trending":
            urls = [trend_abs(f"/{s}/") for s in slugs]
            feed = f"{SETTINGS.site_url.rstrip('/')}/trending/feed.xml"
            sitemaps = [
                trend_abs("/sitemap.xml"),
                f"{SETTINGS.site_url.rstrip('/')}/sitemap_index.xml",
                f"{SETTINGS.site_url.rstrip('/')}/trending/sitemap-hot.xml",
            ]
        else:
            urls = [news_abs(f"/{s}/") for s in slugs]
            feed = news_abs("/feed.xml")
            sitemaps = [
                news_abs("/sitemap.xml"),
                f"{SETTINGS.site_url.rstrip('/')}/sitemap_index.xml",
                news_abs("/news-sitemap.xml"),
            ]
        instant = notify_instant_news_release(
            site_url=SETTINGS.site_url,
            indexnow_key=SETTINGS.indexnow_key,
            article_urls=urls,
            feed_url=feed,
            sitemap_urls=sitemaps,
            deploy_wait_seconds=0,
            retry_attempts=3,
        )
        log.info("Instant pulse (%s, %s urls): %s", kind, len(urls), instant)

    surge = run_index_surge(repo_root)
    log.info(
        "Index surge: headlines=%s full_site=%s",
        surge.get("headline_count"),
        surge.get("full_site_count"),
    )
    try:
        pulse_path.unlink(missing_ok=True)
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())