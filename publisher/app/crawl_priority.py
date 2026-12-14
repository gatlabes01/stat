"""High-priority crawl lists: small sitemaps + IndexNow bursts for backlog indexing."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import SETTINGS
from app.format_dates import parse_utc
from app.seo_ping import (
    merge_indexnow_urls,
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
    path = repo_root / "sitemap_index.xml"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    if loc in text:
        return
    entry = (
        f"\t<sitemap>\n\t\t<loc>{loc}</loc>\n\t\t<lastmod>{lastmod}</lastmod>\n\t</sitemap>\n"
    )
    if "</sitemapindex>" not in text:
        return
    path.write_text(text.replace("</sitemapindex>", entry + "</sitemapindex>", 1), encoding="utf-8")


def ensure_sitemap_index_priority(repo_root: Path, lastmod: str) -> None:
    site = _public_site()
    if not site:
        return
    _ensure_sitemap_loc(repo_root, f"{site}/sitemap-priority.xml", lastmod)
    archive = repo_root / "trending" / "sitemap-archive.xml"
    if archive.is_file():
        _ensure_sitemap_loc(repo_root, f"{site}/trending/sitemap-archive.xml", lastmod)


def collect_indexable_urls(repo_root: Path) -> list[str]:
    """Every live post URL: priority list first, then the full archive."""
    groups: list[list[str]] = []
    for rel in (
        "sitemap-priority.xml",
        "news/sitemap.xml",
        "news/news-sitemap.xml",
        "gta6/sitemap.xml",
        "trending/sitemap.xml",
        "trending/sitemap-archive.xml",
    ):
        path = repo_root / rel
        if path.is_file():
            groups.append(parse_sitemap_locs(path))
    return merge_indexnow_urls(*groups)


def run_index_surge(repo_root: Path) -> dict:
    """IndexNow + sitemap ping for every published post, priority URLs first."""
    refresh_root_priority_sitemap(repo_root)
    urls = collect_indexable_urls(repo_root)
    site = SETTINGS.site_url.rstrip("/")
    report: dict = {"url_count": len(urls), "indexnow": {"skipped": True}, "sitemap_ping": {}}
    if SETTINGS.indexnow_key and urls:
        batches = []
        for start in range(0, len(urls), 2000):
            batches.append(submit_indexnow(site, SETTINGS.indexnow_key, urls[start : start + 2000]))
        report["indexnow"] = {"batches": len(batches), "results": batches}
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