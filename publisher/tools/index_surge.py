"""Ping IndexNow + Google/Bing for sitemap-priority (backlog crawl boost)."""

from __future__ import annotations

import logging
import sys
from pathlib import Path


def _app_root() -> Path:
    return Path(__file__).resolve().parent.parent


ROOT = _app_root()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from app.config import SETTINGS  # noqa: E402
from app.crawl_priority import (  # noqa: E402
    ensure_sitemap_index_priority,
    refresh_root_priority_sitemap,
    run_index_surge,
    update_root_robots,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("index_surge")


def main() -> int:
    repo = Path(SETTINGS.repo_root).resolve()
    refresh_root_priority_sitemap(repo)
    update_root_robots(repo)
    ensure_sitemap_index_priority(repo, __import__("datetime").datetime.now(__import__("datetime").timezone.utc).strftime("%Y-%m-%d"))
    report = run_index_surge(repo)
    log.info("Index surge: %s", report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())