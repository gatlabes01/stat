from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app import database as db
from app.config import SETTINGS
from app.paths import project_root
from app.format_dates import (
    format_story_date,
    parse_utc,
    to_google_news_iso,
    to_iso8601,
    to_rss_pub_date,
)
from app.faq_util import faq_to_schema, news_faq_fallback, parse_faq_json
from app.htmltext import decode_html_text
from app.crawl_priority import (
    bump_sitemap_index_lastmods,
    ensure_sitemap_index_priority,
    refresh_homepage_latest,
    refresh_root_priority_sitemap,
    update_root_robots,
)
from app.seo_ping import ensure_indexnow_key_file, escape_xml_text
from app.sync import COPYRIGHT_NOTICE

TEMPLATES = project_root() / "templates"


def export_root() -> Path:
    raw = os.environ.get("EXPORT_DIR")
    root = project_root()
    return Path(raw) if raw else root / "site"


def _news_segment() -> str:
    return SETTINGS.news_base_path.lstrip("/") or "news"


def news_root_dir(out: Path | None = None) -> Path:
    base = out or export_root()
    return base / _news_segment()


_SKIP_STORY_DIRS = frozenset({"media", "static", "article", "articles", "archive"})


def _url_for(path: str) -> str:
    """Paths under the news section only (e.g. /news/foo/)."""
    nb = SETTINGS.news_base_path.rstrip("/")
    if path in ("", "/"):
        return f"{nb}/"
    if not path.startswith("/"):
        path = "/" + path
    if path.startswith(f"{nb}/") or path == nb:
        return path
    legacy = (SETTINGS.site_base_path or "").rstrip("/")
    if legacy and path.startswith(f"{legacy}/"):
        return path
    return f"{nb}{path}"


def _abs_url(path: str) -> str:
    return f"{SETTINGS.site_url.rstrip('/')}{_url_for(path)}"


def _rewrite_body(html: str) -> str:
    if not html:
        return html
    nb = SETTINGS.news_base_path.rstrip("/")
    html = html.replace('src="/media/', f'src="{nb}/media/')
    html = html.replace('src="/static/', f'src="{nb}/static/')
    legacy = (SETTINGS.site_base_path or "").rstrip("/")
    if legacy:
        html = html.replace('src="/media/', f'src="{legacy}/media/')
    if SETTINGS.site_url.startswith("http"):
        html = re.sub(
            rf'src="{re.escape(nb)}/media/([^"]+)"',
            lambda m: f'src="{_abs_url("/media/" + m.group(1))}"',
            html,
        )
    return html


def _news_thumb_url(slug: str, *roots: Path) -> str | None:
    for root in roots:
        if not root:
            continue
        for name in ("01.webp", "01.jpg", "01.jpeg", "01.png"):
            if (root / slug / name).is_file():
                return _url_for(f"/media/{slug}/{name}")
    return None


def _ensure_news_sitemap_index(repo_root: Path, lastmod: str) -> None:
    base = f"{SETTINGS.site_url.rstrip('/')}{SETTINGS.news_base_path.rstrip('/')}"
    wanted = (
        f"{base}/sitemap.xml",
        f"{base}/news-sitemap.xml",
    )
    for name in ("sitemap_index.xml",):
        path = repo_root / name
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        changed = False
        for loc in wanted:
            if loc in text:
                continue
            entry = (
                f"\t<sitemap>\n\t\t<loc>{loc}</loc>\n\t\t<lastmod>{lastmod}</lastmod>\n\t</sitemap>\n"
            )
            if "</sitemapindex>" in text:
                text = text.replace("</sitemapindex>", entry + "</sitemapindex>")
                changed = True
        if changed:
            path.write_text(text, encoding="utf-8")


def _news_sitemap_hours() -> int:
    try:
        return max(24, int(__import__("os").environ.get("NEWS_SITEMAP_HOURS", "168")))
    except ValueError:
        return 168


def _write_google_news_sitemap(story_rows: list[dict], news_out: Path) -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=_news_sitemap_hours())
    lines: list[str] = []
    pub_name = escape_xml_text(SETTINGS.site_name)
    for s in story_rows:
        slug = s.get("slug")
        if not slug:
            continue
        dt = parse_utc(s.get("published_at"))
        if dt and dt < cutoff:
            continue
        loc = _abs_url(f"/{slug}/")
        title = escape_xml_text(s.get("title") or s.get("seo_title") or slug)
        when = to_google_news_iso(s.get("published_at"))
        lines.append(
            "  <url>\n"
            f"    <loc>{loc}</loc>\n"
            "    <news:news>\n"
            "      <news:publication>\n"
            f"        <news:name>{pub_name}</news:name>\n"
            "        <news:language>en</news:language>\n"
            "      </news:publication>\n"
            f"      <news:publication_date>{when}</news:publication_date>\n"
            f"      <news:title>{title}</news:title>\n"
            "    </news:news>\n"
            "  </url>"
        )
    if not lines:
        return
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"\n'
        '        xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">\n'
        + "\n".join(lines)
        + "\n</urlset>\n"
    )
    (news_out / "news-sitemap.xml").write_text(body, encoding="utf-8")


def _sitemap_lastmod(published_at: str | None, enriched_at: str | None) -> str:
    candidates: list[str] = []
    for raw in (published_at, enriched_at):
        if not raw:
            continue
        candidates.append(str(raw)[:10])
    return max(candidates) if candidates else datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _related_news(stories: list, idx: int, limit: int = 8) -> list[dict]:
    links: list[dict] = []
    for j in range(idx + 1, len(stories)):
        s = stories[j]
        slug = s.get("slug")
        if not slug:
            continue
        title = s.get("seo_title") or s.get("title") or slug
        links.append({"url": _url_for(f"/{slug}/"), "title": title})
        if len(links) >= limit:
            break
    return links


def _copy_tree(src: Path, dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest)


def _trending_sidebar_links(limit: int = 10) -> list[dict]:
    try:
        from app import trending_db as tdb

        conn = tdb.connect()
        tdb.init_db(conn)
        rows = tdb.published_topics(conn, limit=limit)
        conn.close()
    except Exception:
        return []
    base = SETTINGS.trending_base_path.rstrip("/")
    return [
        {
            "url": f"{base}/{dict(r)['slug']}/",
            "title": dict(r).get("h1") or dict(r).get("keyword") or dict(r)["slug"],
        }
        for r in rows
    ]


def export_static_site(export_dir: Path | None = None) -> dict:
    """Export TMZ articles under site/news/ (or NEWS_BASE_PATH). Does not touch site root."""
    out = export_dir or export_root()
    out.mkdir(parents=True, exist_ok=True)
    news_out = news_root_dir(out)
    trending_links = _trending_sidebar_links()

    conn = db.connect()
    db.init_db(conn)
    stories = conn.execute(
        """
        SELECT * FROM stories
        WHERE status = 'published' AND article_body IS NOT NULL AND slug IS NOT NULL
        ORDER BY published_at DESC, id DESC
        """
    ).fetchall()
    slugs = db.all_published_slugs(conn)
    conn.close()

    env = Environment(
        loader=FileSystemLoader(TEMPLATES),
        autoescape=select_autoescape(["html", "xml"]),
    )
    env.globals.update(
        {
            "site_name": SETTINGS.site_name,
            "site_url": SETTINGS.site_url,
            "site_base_path": SETTINGS.site_base_path,
            "news_base_path": SETTINGS.news_base_path,
            "url_for": _url_for,
            "abs_url": _abs_url,
            "copyright_notice": COPYRIGHT_NOTICE,
            "google_site_verification": SETTINGS.google_site_verification,
        }
    )

    article_tpl = env.get_template("export/article.html")
    index_tpl = env.get_template("export/index.html")
    feed_tpl = env.get_template("export/feed.xml")

    news_out.mkdir(parents=True, exist_ok=True)
    story_rows = [dict(row) for row in stories]

    for idx, story in enumerate(story_rows):
        for key in ("title", "seo_title", "meta_description", "source_title"):
            if story.get(key):
                story[key] = decode_html_text(story[key])
        src = (story.get("source_title") or "").strip().lower()
        tit = (story.get("title") or "").strip().lower()
        seo = (story.get("seo_title") or "").strip()
        if src and tit and src == tit and seo:
            story["title"] = seo.replace(" | Detailz", "").replace("| Detailz", "").strip()
        story["article_body"] = _rewrite_body(decode_html_text(story.get("article_body") or ""))
        slug = story["slug"]
        if not slug or slug in _SKIP_STORY_DIRS:
            continue
        dest = news_out / slug
        dest.mkdir(parents=True, exist_ok=True)
        canonical = _abs_url(f"/{slug}/")
        local_thumb = _news_thumb_url(slug, news_out / "media", project_root() / "data" / "media")
        img = local_thumb or story.get("image_url") or ""
        if img.startswith("http"):
            story["image_url"] = img
            story["image_url_abs"] = img
        elif img:
            if not img.startswith(SETTINGS.news_base_path):
                img = _url_for(img)
            story["image_url"] = img
            story["image_url_abs"] = f"{SETTINGS.site_url.rstrip('/')}{img}"
        else:
            story["image_url_abs"] = ""
        story["published_label"] = format_story_date(story.get("published_at"))
        story["published_iso"] = to_iso8601(story.get("published_at"))
        story["rss_pub_date"] = to_rss_pub_date(story.get("published_at"))
        story["modified_iso"] = to_iso8601(story.get("enriched_at") or story.get("published_at"))
        faq_raw = parse_faq_json(story.get("faq_json"))
        if not faq_raw:
            faq_raw = news_faq_fallback(story.get("title") or story.get("seo_title") or slug)
        story["faq_schema"] = faq_to_schema(faq_raw)
        meta_desc = (story.get("meta_description") or story.get("seo_title") or story.get("title") or "")[:300]
        story["meta_description_short"] = meta_desc
        adj: dict[str, dict | None] = {"prev": None, "next": None}
        if idx + 1 < len(story_rows):
            p = story_rows[idx + 1]
            adj["prev"] = {
                "url": _url_for(f"/{p['slug']}/"),
                "title": p.get("seo_title") or p.get("title") or p["slug"],
            }
        if idx > 0:
            n = story_rows[idx - 1]
            adj["next"] = {
                "url": _url_for(f"/{n['slug']}/"),
                "title": n.get("seo_title") or n.get("title") or n["slug"],
            }
        (dest / "index.html").write_text(
            article_tpl.render(
                story=story,
                canonical=canonical,
                extra_head="",
                trending_links=trending_links,
                related_news=_related_news(story_rows, idx),
                adjacent=adj,
            ),
            encoding="utf-8",
        )

    index_stories = []
    for s in story_rows:
        for key in ("title", "seo_title", "meta_description"):
            if s.get(key):
                s[key] = decode_html_text(s[key])
        local_thumb = _news_thumb_url(
            s.get("slug") or "", news_out / "media", project_root() / "data" / "media"
        )
        img = local_thumb or s.get("image_url") or ""
        if img.startswith("/") and SETTINGS.news_base_path not in img:
            s["image_url"] = _url_for(img if img.startswith("/media") else f"/media/{s.get('slug','')}/01.webp")
        elif local_thumb:
            s["image_url"] = local_thumb
        s["published_label"] = format_story_date(s.get("published_at"))
        index_stories.append(s)

    item_list = [
        {
            "@type": "ListItem",
            "position": i + 1,
            "name": (s.get("seo_title") or s.get("title") or s["slug"])[:120],
            "url": _abs_url(f"/{s['slug']}/"),
        }
        for i, s in enumerate(index_stories[:100])
        if s.get("slug")
    ]

    (news_out / "index.html").write_text(
        index_tpl.render(
            stories=index_stories,
            total=len(stories),
            site_tagline=SETTINGS.site_tagline,
            item_list=item_list,
        ),
        encoding="utf-8",
    )

    (news_out / "feed.xml").write_text(
        feed_tpl.render(stories=[dict(s) for s in story_rows]),
        encoding="utf-8",
    )

    sitemap_urls = [
        f"  <url><loc>{_abs_url('/')}</loc><changefreq>hourly</changefreq><priority>0.9</priority></url>"
    ]
    seen_slugs = set()
    fresh_cutoff = datetime.now(timezone.utc) - timedelta(hours=_news_sitemap_hours())
    rank = 0
    for slug, published_at, enriched_at in slugs:
        if not slug or slug in _SKIP_STORY_DIRS or slug in seen_slugs:
            continue
        seen_slugs.add(slug)
        rank += 1
        lastmod = _sitemap_lastmod(published_at, enriched_at)
        loc = _abs_url(f"/{slug}/")
        dt = parse_utc(published_at)
        if rank <= 40 or (dt and dt >= fresh_cutoff):
            cf, pri = "hourly", "0.95"
        elif rank <= 200:
            cf, pri = "daily", "0.85"
        else:
            cf, pri = "weekly", "0.8"
        sitemap_urls.append(
            f"  <url><loc>{loc}</loc><lastmod>{lastmod}</lastmod>"
            f"<changefreq>{cf}</changefreq><priority>{pri}</priority></url>"
        )
    # Older stories stay on disk after they drop out of the database.
    # They still need a sitemap URL or Google never discovers them.
    disk_lastmod = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    for child in sorted(news_out.iterdir(), key=lambda p: p.name):
        if not child.is_dir() or child.name in _SKIP_STORY_DIRS or child.name in seen_slugs:
            continue
        if not (child / "index.html").is_file():
            continue
        seen_slugs.add(child.name)
        sitemap_urls.append(
            f"  <url><loc>{_abs_url(f'/{child.name}/')}</loc><lastmod>{disk_lastmod}</lastmod>"
            f"<changefreq>weekly</changefreq><priority>0.6</priority></url>"
        )
    sitemap = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(sitemap_urls)
        + "\n</urlset>\n"
    )
    (news_out / "sitemap.xml").write_text(sitemap, encoding="utf-8")
    _write_google_news_sitemap(story_rows, news_out)

    robot_lines = [
        "User-agent: *",
        "Allow: /",
        f"Sitemap: {_abs_url('/sitemap.xml')}",
    ]
    if (news_out / "news-sitemap.xml").is_file():
        robot_lines.append(f"Sitemap: {_abs_url('/news-sitemap.xml')}")
    (news_out / "robots.txt").write_text("\n".join(robot_lines) + "\n", encoding="utf-8")

    legacy_articles = news_out / "article"
    if legacy_articles.is_dir():
        shutil.rmtree(legacy_articles, ignore_errors=True)

    static_src = project_root() / "static"
    if static_src.exists():
        _copy_tree(static_src, news_out / "static")

    media_src = project_root() / "data" / "media"
    media_dest = news_out / "media"
    media_dest.mkdir(parents=True, exist_ok=True)
    if media_src.exists():
        for slug_dir in media_src.iterdir():
            if not slug_dir.is_dir():
                continue
            target = media_dest / slug_dir.name
            target.mkdir(parents=True, exist_ok=True)
            for f in slug_dir.iterdir():
                if f.is_file():
                    shutil.copy2(f, target / f.name)

    repo_root = export_root()
    ensure_indexnow_key_file(repo_root, SETTINGS.indexnow_key)

    generated = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lastmod_day = generated[:10]
    _ensure_news_sitemap_index(repo_root, lastmod_day)
    refresh_root_priority_sitemap(repo_root)
    update_root_robots(repo_root)
    ensure_sitemap_index_priority(repo_root, lastmod_day)
    bump_sitemap_index_lastmods(repo_root, lastmod_day)
    refresh_homepage_latest(repo_root)
    (news_out / "publish-meta.json").write_text(
        json.dumps(
            {
                "generated_at": generated,
                "article_count": len(stories),
                "site_url": SETTINGS.site_url,
                "news_path": SETTINGS.news_base_path,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    return {
        "export_dir": str(news_out),
        "articles": len(stories),
        "generated_at": generated,
        "news_url": _abs_url("/"),
    }