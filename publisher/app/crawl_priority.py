"""High-priority crawl lists: small sitemaps + IndexNow bursts for backlog indexing."""

from __future__ import annotations

import html
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from app.config import SETTINGS
from app.format_dates import parse_utc
from app.seo_ping import (
    parse_sitemap_locs,
    ping_sitemaps,
    submit_indexnow,
)


def recent_days() -> int:
    return int(os.environ.get("TRENDING_SITEMAP_RECENT_DAYS", "21"))


def sitemap_cap() -> int:
    return max(50, int(os.environ.get("TRENDING_SITEMAP_CAP", "250")))


def topic_published_at(topic: dict, published_by_slug: dict[str, str]) -> datetime | None:
    slug = topic.get("slug") or ""
    raw = published_by_slug.get(slug) or topic.get("published_at")
    return parse_utc(raw)


def split_topics_recent(
    topics: list[dict], published_by_slug: dict[str, str], *, days: int | None = None
) -> tuple[list[dict], list[dict]]:
    """Primary sitemap = newest N URLs (crawl budget); archive holds the long tail."""
    del days  # reserved for future date-window tuning
    cap = sitemap_cap()
    ranked = sorted(
        topics,
        key=lambda t: topic_published_at(t, published_by_slug)
        or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    return ranked[:cap], ranked[cap:]


def _urlset_lines(urls: list[tuple[str, str]], *, changefreq: str, priority: str) -> list[str]:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for loc, lastmod in urls:
        lines.append(
            f"  <url><loc>{loc}</loc><lastmod>{lastmod}</lastmod>"
            f"<changefreq>{changefreq}</changefreq><priority>{priority}</priority></url>"
        )
    lines.append("</urlset>")
    return lines


def write_trending_sitemap_files(
    trend_out: Path,
    recent_topics: list[dict],
    archive_topics: list[dict],
    published_by_slug: dict[str, str],
    abs_url,
) -> None:
    lastmod = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    hub = (abs_url("/"), lastmod)

    def rows(topics: list[dict]) -> list[tuple[str, str]]:
        out = [hub]
        for topic in topics:
            slug = topic["slug"]
            published_at = published_by_slug.get(slug) or topic.get("published_at") or ""
            lm = (published_at or lastmod)[:10]
            out.append((abs_url(f"/{slug}/"), lm))
        return out

    recent_urls = rows(recent_topics)
    (trend_out / "sitemap.xml").write_text(
        "\n".join(_urlset_lines(recent_urls, changefreq="daily", priority="0.85")) + "\n",
        encoding="utf-8",
    )
    if archive_topics:
        archive_urls = rows(archive_topics)
        (trend_out / "sitemap-archive.xml").write_text(
            "\n".join(_urlset_lines(archive_urls, changefreq="weekly", priority="0.4")) + "\n",
            encoding="utf-8",
        )


def refresh_root_priority_sitemap(repo_root: Path) -> Path:
    """Small combined sitemap for Google crawl priority (news + recent trending)."""
    site = SETTINGS.site_url.rstrip("/")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    urls: list[tuple[str, str]] = [
        (f"{site}/", today),
        (f"{site}/news/", today),
        (f"{site}/trending/", today),
    ]
    news_map = repo_root / "news"
    for name in ("sitemap.xml", "news-sitemap.xml"):
        path = news_map / name
        if path.is_file():
            for loc in parse_sitemap_locs(path):
                if loc.endswith("/news/"):
                    continue
                urls.append((loc, today))
    trend_main = repo_root / "trending" / "sitemap.xml"
    if trend_main.is_file():
        for loc in parse_sitemap_locs(trend_main):
            if loc.endswith("/trending/"):
                continue
            urls.append((loc, today))

    seen: set[str] = set()
    deduped: list[tuple[str, str]] = []
    for loc, lm in urls:
        if loc in seen:
            continue
        seen.add(loc)
        deduped.append((loc, lm))

    out = repo_root / "sitemap-priority.xml"
    out.write_text(
        "\n".join(_urlset_lines(deduped, changefreq="daily", priority="0.9")) + "\n",
        encoding="utf-8",
    )
    return out


def _public_site() -> str | None:
    site = SETTINGS.site_url.rstrip("/")
    if not site.startswith("https://"):
        return None
    return site


def update_root_robots(repo_root: Path) -> None:
    site = _public_site()
    if not site:
        return
    path = repo_root / "robots.txt"
    extras = [
        f"Sitemap: {site}/sitemap-priority.xml",
        f"Sitemap: {site}/news/sitemap.xml",
        f"Sitemap: {site}/trending/sitemap.xml",
        f"Sitemap: {site}/trending/sitemap-archive.xml",
    ]
    if not path.is_file():
        path.write_text("User-agent: *\nAllow: /\n" + "\n".join(extras) + "\n", encoding="utf-8")
        return
    text = path.read_text(encoding="utf-8")
    missing = [line for line in extras if line not in text]
    if not missing:
        return
    path.write_text(text.rstrip() + "\n" + "\n".join(missing) + "\n", encoding="utf-8")


def _ensure_sitemap_loc(repo_root: Path, loc: str, lastmod: str) -> None:
    """Add a child sitemap, or refresh its lastmod so Google refetches it."""
    path = repo_root / "sitemap_index.xml"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    entry = f"\t<sitemap>\n\t\t<loc>{loc}</loc>\n\t\t<lastmod>{lastmod}</lastmod>\n\t</sitemap>\n"
    text = re.sub(
        rf"<sitemap>\s*<loc>\s*{re.escape(loc)}\s*</loc>.*?</sitemap>\s*",
        "",
        text,
        flags=re.S,
    )
    if "</sitemapindex>" not in text:
        return
    path.write_text(text.replace("</sitemapindex>", entry + "</sitemapindex>", 1), encoding="utf-8")


def ensure_sitemap_index_priority(repo_root: Path, lastmod: str) -> None:
    site = _public_site()
    if not site:
        return
    for rel in (
        "/sitemap-priority.xml",
        "/news/sitemap.xml",
        "/news/news-sitemap.xml",
        "/trending/sitemap.xml",
        "/trending/sitemap-archive.xml",
        "/gta6/sitemap.xml",
    ):
        if (repo_root / rel.lstrip("/")).is_file():
            _ensure_sitemap_loc(repo_root, f"{site}{rel}", lastmod)


def refresh_homepage_latest(repo_root: Path) -> None:
    """Put fresh post links on the indexed homepage so Google has a referring page."""
    site = _public_site()
    index = repo_root / "index.html"
    if not site or not index.is_file():
        return
    text = index.read_text(encoding="utf-8")
    if 'href="/news/"' not in text:
        text = text.replace(
            '<a href="/trending/">Trending</a></li>',
            '<a href="/trending/">Trending</a></li><li class="menu-item"><a href="/news/">News</a></li>',
        )
    links: list[tuple[str, str]] = []
    seen: set[str] = set()
    hubs = {site, f"{site}/news", f"{site}/trending", f"{site}/gta6"}

    def add(loc: str) -> bool:
        clean = loc.split("?", 1)[0].rstrip("/")
        if clean in seen or clean in hubs:
            return False
        seen.add(clean)
        label = clean.rsplit("/", 1)[-1].replace("-", " ").strip()
        if not label:
            return False
        links.append((clean + "/", label[:90]))
        return True

    for rel, limit in (("news/sitemap.xml", 12), ("trending/sitemap.xml", 12)):
        path = repo_root / rel
        if not path.is_file():
            continue
        kept = 0
        for loc in parse_sitemap_locs(path):
            if not loc.startswith(site + "/"):
                continue
            if add(loc):
                kept += 1
            if kept >= limit:
                break
    if links:
        items = "\n".join(
            f'<li><a href="{html.escape(url, quote=True)}">{html.escape(label)}</a></li>'
            for url, label in links
        )
        block = (
            "<!-- detailz-latest:start -->\n"
            '<section class="detailz-latest" aria-label="Latest on Detailz">\n'
            "<h2>Latest on Detailz</h2>\n"
            f"<ul>\n{items}\n</ul>\n"
            '<p><a href="/news/">All news</a> · <a href="/trending/">All trending</a></p>\n'
            "</section>\n"
            "<!-- detailz-latest:end -->"
        )
        start, end = "<!-- detailz-latest:start -->", "<!-- detailz-latest:end -->"
        if start in text and end in text:
            text = re.sub(re.escape(start) + r".*?" + re.escape(end), block, text, count=1, flags=re.S)
        else:
            needle = '<div id="primary" class="vce-main-content">'
            if needle in text:
                text = text.replace(needle, needle + "\n" + block, 1)
    index.write_text(text, encoding="utf-8")


def run_index_surge(repo_root: Path) -> dict:
    """IndexNow the priority list only. The archive stays in the sitemap index for Google."""
    refresh_root_priority_sitemap(repo_root)
    refresh_homepage_latest(repo_root)
    priority_path = repo_root / "sitemap-priority.xml"
    urls = parse_sitemap_locs(priority_path)
    site = SETTINGS.site_url.rstrip("/")
    report: dict = {"url_count": len(urls), "indexnow": {"skipped": True}, "sitemap_ping": {}}
    if SETTINGS.indexnow_key and urls:
        report["indexnow"] = submit_indexnow(site, SETTINGS.indexnow_key, urls)
    ping_targets = [
        f"{site}/sitemap-priority.xml",
        f"{site}/news/sitemap.xml",
        f"{site}/trending/sitemap.xml",
        f"{site}/trending/sitemap-archive.xml",
        f"{site}/sitemap_index.xml",
    ]
    if (repo_root / "news" / "news-sitemap.xml").is_file():
        ping_targets.insert(2, f"{site}/news/news-sitemap.xml")
    report["sitemap_ping"] = ping_sitemaps(ping_targets)
    return report