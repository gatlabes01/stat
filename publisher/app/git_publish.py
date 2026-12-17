from __future__ import annotations

import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from app.config import SETTINGS
from app.git_keep import git_add_keep
from app.seo_ping import (
    ensure_indexnow_key_file,
    merge_indexnow_urls,
    notify_instant_news_release,
    parse_sitemap_locs,
    submit_indexnow,
)
from app.crawl_priority import run_index_surge
from app.paths import project_root
from app.publish_pulse import defer_instant_index
from app.static_export import _abs_url, news_root_dir


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )


def publish_to_github(
    export_dir: Path | None = None,
    message: str | None = None,
    new_slugs: list[str] | None = None,
    breaking_slugs: list[str] | None = None,
) -> dict:
    root = Path(SETTINGS.repo_root).resolve()
    news_dir = news_root_dir(export_dir).resolve()
    if not (root / ".git").exists():
        raise RuntimeError(f"No git repo at {root}. Run git init and add a GitHub remote first.")

    try:
        rel_site = news_dir.relative_to(root)
    except ValueError as exc:
        raise RuntimeError(f"News export {news_dir} is not under repo root {root}") from exc

    rel_paths = [str(rel_site)]
    for extra in (
        "sitemap-priority.xml",
        "sitemap-trending-hot.xml",
        "robots.txt",
        "sitemap_index.xml",
        "index.html",
    ):
        p = root / extra
        if p.is_file():
            try:
                rel_paths.append(str(p.relative_to(root)))
            except ValueError:
                pass
    key_file = ensure_indexnow_key_file(root, SETTINGS.indexnow_key)
    if key_file and key_file.exists():
        rel_paths.append(key_file.name)

    db_path = project_root() / "data" / "stories.db"
    db_rel: str | None = None
    if db_path.is_file():
        try:
            db_rel = str(db_path.relative_to(root))
        except ValueError:
            db_rel = None
    if db_rel:
        rel_paths.append(db_rel)

    commit_msg = message or f"Publish news {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC} [CI Skip]"
    if message and "[CI Skip]" not in message and "[skip ci]" not in message.lower():
        commit_msg = f"{message} [CI Skip]"

    news_rel = str(rel_site).replace("\\", "/")
    for rel in rel_paths:
        extra = [f"{news_rel}/article"] if rel.replace("\\", "/") == news_rel else None
        add = git_add_keep(root, rel, force=(rel == db_rel), allow_delete=extra)
        if add.returncode != 0:
            raise RuntimeError(add.stderr or add.stdout)

    status = _run(["git", "status", "--porcelain"] + rel_paths, root)
    if not status.stdout.strip():
        return {"pushed": False, "reason": "no_changes", "branch": SETTINGS.git_branch}

    commit = _run(["git", "commit", "-m", commit_msg], root)
    if commit.returncode != 0:
        raise RuntimeError(commit.stderr or commit.stdout)

    last_err = ""
    for attempt in range(6):
        fetch = _run(["git", "fetch", SETTINGS.git_remote, SETTINGS.git_branch], root)
        if fetch.returncode != 0:
            last_err = fetch.stderr or fetch.stdout or "git fetch failed"
            time.sleep(2 * (attempt + 1))
            continue
        pull = _run(
            [
                "git",
                "pull",
                "--rebase",
                "--autostash",
                SETTINGS.git_remote,
                SETTINGS.git_branch,
            ],
            root,
        )
        if pull.returncode != 0:
            last_err = pull.stderr or pull.stdout or "git pull --rebase failed"
            _run(["git", "rebase", "--abort"], root)
            time.sleep(2 * (attempt + 1))
            continue
        push = _run(["git", "push", SETTINGS.git_remote, SETTINGS.git_branch], root)
        if push.returncode == 0:
            last_err = ""
            break
        last_err = push.stderr or push.stdout or "git push failed"
        time.sleep(2 * (attempt + 1))
    if last_err:
        raise RuntimeError(last_err)

    site_base = SETTINGS.site_url.rstrip("/")
    sitemap_urls = [
        _abs_url("/sitemap.xml"),
        f"{site_base}/sitemap_index.xml",
    ]
    if (news_dir / "news-sitemap.xml").is_file():
        sitemap_urls.append(_abs_url("/news-sitemap.xml"))

    breaking = breaking_slugs if breaking_slugs is not None else (new_slugs or [])
    article_urls = [_abs_url(f"/{s}/") for s in breaking if s]
    feed_url = _abs_url("/feed.xml")

    instant: dict = {"skipped": True, "deferred": defer_instant_index()}
    surge: dict = {"skipped": True}
    if not defer_instant_index():
        if article_urls:
            instant = notify_instant_news_release(
                site_url=SETTINGS.site_url,
                indexnow_key=SETTINGS.indexnow_key,
                article_urls=article_urls,
                feed_url=feed_url,
                sitemap_urls=sitemap_urls,
                deploy_wait_seconds=SETTINGS.instant_index_deploy_wait_seconds,
                retry_attempts=2,
            )
            instant["deferred"] = False
        elif SETTINGS.indexnow_key:
            from_sitemap = parse_sitemap_locs(news_dir / "sitemap.xml")
            urls = merge_indexnow_urls([_abs_url("/")], from_sitemap)
            if urls:
                instant = {
                    "indexnow_full": submit_indexnow(SETTINGS.site_url, SETTINGS.indexnow_key, urls),
                    "deferred": False,
                }

        surge = run_index_surge(root)

    return {
        "pushed": True,
        "branch": SETTINGS.git_branch,
        "remote": SETTINGS.git_remote,
        "commit_message": commit_msg,
        "instant_index": instant,
        "index_surge": surge,
        "breaking_count": len(article_urls),
    }
