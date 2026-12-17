"""
Rewrite every trending + news HTML file with current SEO templates (no RSS fetch).

- Trending: refresh_topic_body + secondary titles on all DB topics; re-render disk pages.
- News: static export only (run reenrich_news.py first if many TMZ-duplicate titles remain).
- IndexNow burst + sitemap pings after export.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path


def _app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


ROOT = _app_root()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from app.config import SETTINGS  # noqa: E402
from app.crawl_priority import run_index_surge  # noqa: E402
from app.git_publish import publish_to_github  # noqa: E402
from app.paths import project_root  # noqa: E402
from app.static_export import export_static_site  # noqa: E402
from app.trending_export import export_trending_site  # noqa: E402
from app.trending_git_publish import publish_trending_to_github  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("resurface_site_seo")


def main() -> int:
    parser = argparse.ArgumentParser(description="Full SEO resurface export for detailz.xyz")
    parser.add_argument("--news", action="store_true", help="Also export all news HTML")
    parser.add_argument("--indexnow", action="store_true", help="Run IndexNow + sitemap pings")
    parser.add_argument(
        "--deploy",
        choices=("github", "none"),
        default="github",
        help="Push export to git (trending + news use separate publish helpers)",
    )
    args = parser.parse_args()

    log.info("Exporting trending site (refresh bodies + secondary titles)...")
    trend = export_trending_site()
    log.info("Trending: %s articles -> %s", trend.get("articles"), trend.get("export_dir"))

    news_stats = None
    if args.news:
        log.info("Exporting news static site...")
        news_stats = export_static_site()
        log.info("News: %s articles", news_stats.get("articles"))

    if args.indexnow:
        log.info("IndexNow + sitemap surge...")
        surge = run_index_surge(Path(SETTINGS.repo_root).resolve())
        log.info("Surge: %s", surge)

    if args.deploy == "github":
        pub_t = publish_trending_to_github(new_slugs=[])
        log.info("Trending git: %s", pub_t)
        if args.news:
            pub_n = publish_to_github(new_slugs=[])
            log.info("News git: %s", pub_n)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())