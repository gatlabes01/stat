"""Quick headline IndexNow after deploy (full-site blast runs on index-surge cron)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ["INDEXNOW_BLAST_ALL"] = "0"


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


def main() -> int:
    repo = Path(SETTINGS.repo_root).resolve()
    pulse = repo / ".detailz-pulse.json"
    if pulse.is_file() and SETTINGS.indexnow_key:
        data = json.loads(pulse.read_text(encoding="utf-8"))
        kind = (data.get("kind") or "").lower()
        slugs = [str(s) for s in (data.get("fresh_slugs") or []) if s]
        if slugs:
            site = SETTINGS.site_url.rstrip("/")
            if kind == "trending":
                urls = [trend_abs(f"/{s}/") for s in slugs]
                feed = f"{site}/trending/feed.xml"
            else:
                urls = [news_abs(f"/{s}/") for s in slugs]
                feed = news_abs("/feed.xml")
            notify_instant_news_release(
                site_url=SETTINGS.site_url,
                indexnow_key=SETTINGS.indexnow_key,
                article_urls=urls,
                feed_url=feed,
                sitemap_urls=[f"{site}/sitemap-headlines.xml"],
                deploy_wait_seconds=0,
                retry_attempts=2,
            )
    print(run_index_surge(repo))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())