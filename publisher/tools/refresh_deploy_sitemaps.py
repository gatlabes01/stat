"""Regenerate headline/priority sitemaps on disk before Cloudflare Pages deploy."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path


def _app_root() -> Path:
    return Path(__file__).resolve().parent.parent


ROOT = _app_root()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import SETTINGS  # noqa: E402
from app.crawl_priority import (  # noqa: E402
    bump_sitemap_index_lastmods,
    ensure_sitemap_index_priority,
    refresh_homepage_latest,
    refresh_root_priority_sitemap,
    update_root_robots,
)


def main() -> int:
    repo = Path(SETTINGS.repo_root).resolve()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    refresh_root_priority_sitemap(repo)
    update_root_robots(repo)
    ensure_sitemap_index_priority(repo, today)
    bump_sitemap_index_lastmods(repo, today)
    refresh_homepage_latest(repo)
    headlines = repo / "sitemap-headlines.xml"
    print("headlines", headlines.is_file(), headlines)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())