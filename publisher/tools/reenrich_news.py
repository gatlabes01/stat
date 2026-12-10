"""
Re-enrich published news backlog (no TMZ RSS fetch) -> export -> git push.

Normally not needed: publish-news runs enrich_backlog automatically every 5 minutes.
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

from app.database import connect, count_stories_needing_enrichment, init_db  # noqa: E402
from app.enrich import enrich_backlog  # noqa: E402
from app.git_publish import publish_to_github  # noqa: E402
from app.static_export import export_static_site  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("reenrich_news")


def run(*, batch: int, rounds: int, deploy: str) -> dict:
    conn = connect()
    init_db(conn)
    backlog_start = count_stories_needing_enrichment(conn)
    conn.close()
    log.info("Backlog needing enrichment: %s", backlog_start)

    stats = enrich_backlog(first_batch=batch, rounds=rounds, batch=batch)
    enriched_slugs = [str(s) for s in (stats.get("slugs") or []) if s]

    conn = connect()
    init_db(conn)
    backlog_end = count_stories_needing_enrichment(conn)
    conn.close()

    if int(stats.get("enriched", 0)) == 0 and int(stats.get("attempted", 0)) == 0:
        log.info("Nothing enriched; skipping export/deploy")
        return {
            **{k: stats[k] for k in ("enriched", "failed", "attempted", "rounds_run")},
            "backlog_start": backlog_start,
            "backlog_end": backlog_end,
            "exported": False,
        }

    log.info("Exporting static site...")
    export_result = export_static_site()
    log.info("Exported %s articles -> %s", export_result["articles"], export_result["export_dir"])

    pub: dict = {"pushed": False, "reason": "deploy_skipped"}
    if deploy == "github":
        pub = publish_to_github(new_slugs=enriched_slugs)
        if pub.get("pushed"):
            log.info("Pushed to %s/%s", pub["remote"], pub["branch"])
        else:
            log.info("Git: %s", pub.get("reason"))

    return {
        "enriched": stats.get("enriched", 0),
        "failed": stats.get("failed", 0),
        "attempted": stats.get("attempted", 0),
        "rounds_run": stats.get("rounds_run", 0),
        "backlog_start": backlog_start,
        "backlog_end": backlog_end,
        "exported": True,
        "publish": pub,
        "enriched_slugs": enriched_slugs,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Re-enrich news backlog without TMZ sync")
    parser.add_argument("--batch", type=int, default=40, help="Stories per enrich round")
    parser.add_argument("--rounds", type=int, default=8, help="Max enrich rounds per run")
    parser.add_argument(
        "--deploy",
        choices=("github", "none"),
        default="github",
        help="Push export to git after re-enrich",
    )
    args = parser.parse_args()
    result = run(batch=args.batch, rounds=args.rounds, deploy=args.deploy)
    log.info("Done: %s", result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())