from __future__ import annotations

import logging
import re
import sqlite3
from html import unescape
from pathlib import Path

from app import database as db
from app.config import SETTINGS
from app.paths import project_root
from app.static_export import news_root_dir

log = logging.getLogger(__name__)

_SKIP = {"media", "static", "article"}

_RE_TITLE = re.compile(r"<title>([^<]+)</title>", re.I)
_RE_DESC = re.compile(r'<meta name="description" content="([^"]*)"', re.I)
_RE_PUB = re.compile(r'article:published_time" content="([^"]+)"', re.I)
_RE_MOD = re.compile(r'article:modified_time" content="([^"]+)"', re.I)
_RE_BODY = re.compile(r'<div class="entry-content">(.*?)</div>\s*<', re.I | re.S)


def _parse_story_html(path: Path, slug: str) -> dict | None:
    try:
        html = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    mt = _RE_TITLE.search(html)
    if not mt:
        return None
    title = unescape(mt.group(1).strip())
    md = _RE_DESC.search(html)
    meta = unescape(md.group(1).strip()) if md else ""
    pub = _RE_PUB.search(html)
    mod = _RE_MOD.search(html)
    body_m = _RE_BODY.search(html)
    body = unescape(body_m.group(1).strip()) if body_m else ""
    if len(body) < 40 and meta:
        body = f"<p>{meta}</p>"
    if len(body) < 20:
        return None
    return {
        "guid": f"disk:{slug}",
        "title": title,
        "link": f"{SETTINGS.site_url.rstrip('/')}/news/{slug}/",
        "summary": meta[:500] if meta else None,
        "author": None,
        "published_at": pub.group(1) if pub else None,
        "image_url": None,
        "slug": slug,
        "seo_title": title,
        "meta_description": meta or title,
        "article_body": body,
        "status": "published",
        "enriched_at": mod.group(1) if mod else pub.group(1) if pub else None,
        "source_title": title,
    }


def backfill_stories_from_disk(news_dir: Path | None = None) -> int:
    """Insert published rows for on-disk /news/ articles missing from stories.db."""
    root = news_dir or news_root_dir(Path(SETTINGS.repo_root))
    if not root.is_dir():
        return 0
    conn = db.connect()
    db.init_db(conn)
    known = {
        row[0]
        for row in conn.execute("SELECT slug FROM stories WHERE slug IS NOT NULL").fetchall()
    }
    added = 0
    for child in root.iterdir():
        if not child.is_dir() or child.name in _SKIP:
            continue
        slug = child.name
        if slug in known:
            continue
        idx = child / "index.html"
        if not idx.is_file():
            continue
        row = _parse_story_html(idx, slug)
        if not row:
            continue
        conn.execute(
            """
            INSERT OR IGNORE INTO stories (
                guid, title, link, summary, author, published_at, image_url,
                source_title, slug, seo_title, meta_description, article_body,
                status, enriched_at
            ) VALUES (
                :guid, :title, :link, :summary, :author, :published_at, :image_url,
                :source_title, :slug, :seo_title, :meta_description, :article_body,
                :status, :enriched_at
            )
            """,
            row,
        )
        if conn.total_changes:
            added += 1
    conn.commit()
    conn.close()
    if added:
        log.info("Backfilled %s stories from disk into stories.db", added)
    return added


def backfill_if_sparse() -> int:
    news = news_root_dir(Path(SETTINGS.repo_root))
    if not news.is_dir():
        return 0
    disk = sum(
        1
        for d in news.iterdir()
        if d.is_dir() and d.name not in _SKIP and (d / "index.html").is_file()
    )
    conn = sqlite3.connect(project_root() / "data" / "stories.db")
    pub = conn.execute("SELECT COUNT(*) FROM stories WHERE status='published'").fetchone()[0]
    conn.close()
    if disk <= 0 or pub >= disk * 0.85:
        return 0
    return backfill_stories_from_disk(news)