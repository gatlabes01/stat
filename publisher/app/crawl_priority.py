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
    blast_indexnow_for_ranking,
    collect_all_site_urls,
    merge_indexnow_urls,
    parse_sitemap_locs,
    ping_pubsubhubbub,
    ping_sitemaps,
)


def recent_days() -> int:
    return int(os.environ.get("TRENDING_SITEMAP_RECENT_DAYS", "21"))


def sitemap_cap() -> int:
    return max(50, int(os.environ.get("TRENDING_SITEMAP_CAP", "250")))


def hot_sitemap_cap() -> int:
    return max(20, int(os.environ.get("TRENDING_HOT_SITEMAP_CAP", "100")))


def hot_traffic_threshold() -> int:
    return int(os.environ.get("HOT_TRAFFIC_SCORE", "1200"))


def priority_sitemap_cap() -> int:
    return max(100, int(os.environ.get("PRIORITY_SITEMAP_CAP", "800")))


def headline_sitemap_cap() -> int:
    return max(50, int(os.environ.get("HEADLINE_SITEMAP_CAP", "200")))


def news_sitemap_hours() -> int:
    return max(24, int(os.environ.get("NEWS_SITEMAP_HOURS", "168")))


def topic_published_at(topic: dict, published_by_slug: dict[str, str]) -> datetime | None:
    slug = topic.get("slug") or ""
    raw = published_by_slug.get(slug) or topic.get("published_at")
    return parse_utc(raw)


def topic_heat_rank(
    topic: dict, published_by_slug: dict[str, str], *, now: datetime | None = None
) -> tuple[int, float, str]:
    """Higher sort key = hotter for Google/Bing crawl priority."""
    score = int(topic.get("traffic_score") or 0)
    dt = topic_published_at(topic, published_by_slug)
    ref = now or datetime.now(timezone.utc)
    recency_boost = 0
    if dt:
        age_h = max(0.0, (ref - dt.astimezone(timezone.utc)).total_seconds() / 3600.0)
        recency_boost = int(max(0.0, 72.0 - age_h) * 80)
    pub = published_by_slug.get(topic.get("slug") or "") or topic.get("published_at") or ""
    return (score + recency_boost, dt.timestamp() if dt else 0.0, pub)


def rank_topics_by_heat(
    topics: list[dict], published_by_slug: dict[str, str]
) -> list[dict]:
    now = datetime.now(timezone.utc)
    return sorted(
        topics,
        key=lambda t: topic_heat_rank(t, published_by_slug, now=now),
        reverse=True,
    )


def hot_topics(
    topics: list[dict], published_by_slug: dict[str, str], *, limit: int | None = None
) -> list[dict]:
    cap = limit if limit is not None else hot_sitemap_cap()
    min_score = hot_traffic_threshold()
    ranked = rank_topics_by_heat(topics, published_by_slug)
    out: list[dict] = []
    for topic in ranked:
        if int(topic.get("traffic_score") or 0) < min_score:
            break
        out.append(topic)
        if len(out) >= cap:
            break
    if len(out) < min(12, cap):
        for topic in ranked:
            if topic in out:
                continue
            out.append(topic)
            if len(out) >= min(12, cap):
                break
    return out


def split_topics_recent(
    topics: list[dict], published_by_slug: dict[str, str], *, days: int | None = None
) -> tuple[list[dict], list[dict]]:
    """Primary sitemap = hottest + freshest URLs; archive holds the long tail."""
    del days
    cap = sitemap_cap()
    ranked = rank_topics_by_heat(topics, published_by_slug)
    return ranked[:cap], ranked[cap:]


def _urlset_lines(
    urls: list[tuple[str, str]],
    *,
    changefreq: str,
    priority: str,
    per_url_meta: list[tuple[str, str]] | None = None,
) -> list[str]:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    meta = per_url_meta or []
    for i, (loc, lastmod) in enumerate(urls):
        cf, pri = (meta[i] if i < len(meta) else (changefreq, priority))
        lines.append(
            f"  <url><loc>{loc}</loc><lastmod>{lastmod}</lastmod>"
            f"<changefreq>{cf}</changefreq><priority>{pri}</priority></url>"
        )
    lines.append("</urlset>")
    return lines


def write_hot_trending_sitemap(
    trend_out: Path,
    hot_list: list[dict],
    published_by_slug: dict[str, str],
    abs_url,
) -> Path | None:
    if not hot_list:
        return None
    lastmod = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    urls: list[tuple[str, str]] = [(abs_url("/"), lastmod)]
    meta: list[tuple[str, str]] = [("hourly", "0.95")]
    for topic in hot_list:
        slug = topic["slug"]
        lm = (published_by_slug.get(slug) or topic.get("published_at") or lastmod)[:10]
        urls.append((abs_url(f"/{slug}/"), lastmod))
        meta.append(("hourly", "1.0"))
    path = trend_out / "sitemap-hot.xml"
    path.write_text(
        "\n".join(
            _urlset_lines(urls, changefreq="hourly", priority="0.9", per_url_meta=meta)
        )
        + "\n",
        encoding="utf-8",
    )
    return path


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
    hot_slugs = {
        t["slug"]
        for t in hot_topics(recent_topics, published_by_slug)
        if t.get("slug")
    }
    meta: list[tuple[str, str]] = []
    for loc, _lm in recent_urls:
        if loc.endswith("/trending/"):
            meta.append(("hourly", "0.9"))
        elif any(f"/{slug}/" in loc for slug in hot_slugs):
            meta.append(("hourly", "1.0"))
        else:
            meta.append(("daily", "0.85"))
    (trend_out / "sitemap.xml").write_text(
        "\n".join(
            _urlset_lines(
                recent_urls, changefreq="daily", priority="0.85", per_url_meta=meta
            )
        )
        + "\n",
        encoding="utf-8",
    )
    if archive_topics:
        archive_urls = rows(archive_topics)
        (trend_out / "sitemap-archive.xml").write_text(
            "\n".join(_urlset_lines(archive_urls, changefreq="weekly", priority="0.4")) + "\n",
            encoding="utf-8",
        )


def collect_strongest_crawl_urls(repo_root: Path, site: str, *, cap: int | None = None) -> list[str]:
    """Headline-first URL list for IndexNow and sitemap-priority (news + hot trending)."""
    limit = cap if cap is not None else priority_sitemap_cap()
    site = site.rstrip("/")
    hubs = {f"{site}/", f"{site}/news/", f"{site}/trending/"}
    ordered_sources = (
        ("news/news-sitemap.xml", 220),
        ("trending/sitemap-hot.xml", 120),
        ("sitemap-trending-hot.xml", 80),
        ("news/sitemap.xml", 280),
        ("trending/sitemap.xml", 120),
    )
    out: list[str] = [f"{site}/", f"{site}/news/", f"{site}/trending/"]
    seen = set(out)
    for rel, sub_cap in ordered_sources:
        path = repo_root / rel
        if not path.is_file():
            continue
        kept = 0
        for loc in parse_sitemap_locs(path):
            if loc in seen or loc.rstrip("/") in {h.rstrip("/") for h in hubs}:
                continue
            if not loc.startswith(site + "/"):
                continue
            seen.add(loc)
            out.append(loc)
            kept += 1
            if kept >= sub_cap or len(out) >= limit:
                break
        if len(out) >= limit:
            break
    return out[:limit]


def write_headline_sitemap(repo_root: Path) -> Path | None:
    site = _public_site()
    if not site:
        return None
    urls = collect_strongest_crawl_urls(
        repo_root, site, cap=headline_sitemap_cap()
    )
    if len(urls) < 4:
        return None
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rows = [(u, today) for u in urls]
    meta: list[tuple[str, str]] = []
    news_prefix = f"{site}/news/"
    trend_prefix = f"{site}/trending/"
    for u in urls:
        if u.endswith("/news/") or u.endswith("/trending/") or u == f"{site}/":
            meta.append(("hourly", "0.95"))
        elif u.startswith(news_prefix):
            meta.append(("hourly", "1.0"))
        elif u.startswith(trend_prefix):
            meta.append(("hourly", "0.98"))
        else:
            meta.append(("daily", "0.92"))
    out = repo_root / "sitemap-headlines.xml"
    out.write_text(
        "\n".join(
            _urlset_lines(rows, changefreq="hourly", priority="0.95", per_url_meta=meta)
        )
        + "\n",
        encoding="utf-8",
    )
    return out


def refresh_root_priority_sitemap(repo_root: Path) -> Path:
    """Small combined sitemap for Google crawl priority (news + recent trending)."""
    site = SETTINGS.site_url.rstrip("/")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    strongest = collect_strongest_crawl_urls(repo_root, site)
    deduped = [(loc, today) for loc in strongest]

    out = repo_root / "sitemap-priority.xml"
    meta: list[tuple[str, str]] = []
    for loc, _ in deduped:
        if loc.endswith("/news/") or loc.endswith("/trending/") or loc == f"{site}/":
            meta.append(("hourly", "0.95"))
        elif "/news/" in loc:
            meta.append(("hourly", "1.0"))
        elif loc.startswith(f"{site}/trending/"):
            meta.append(("hourly", "0.98"))
        else:
            meta.append(("daily", "0.9"))
    out.write_text(
        "\n".join(
            _urlset_lines(deduped, changefreq="daily", priority="0.9", per_url_meta=meta)
        )
        + "\n",
        encoding="utf-8",
    )
    write_headline_sitemap(repo_root)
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
    extras = [f"Sitemap: {site}/sitemap-priority.xml", f"Sitemap: {site}/sitemap-headlines.xml"]
    for rel in (
        "news/sitemap.xml",
        "news/news-sitemap.xml",
        "trending/sitemap-hot.xml",
        "trending/sitemap.xml",
        "trending/sitemap-archive.xml",
    ):
        if (repo_root / rel).is_file():
            extras.append(f"Sitemap: {site}/{rel}")
    if not path.is_file():
        path.write_text("User-agent: *\nAllow: /\n" + "\n".join(extras) + "\n", encoding="utf-8")
        return
    text = path.read_text(encoding="utf-8")
    missing = [line for line in extras if line not in text]
    if not missing:
        return
    path.write_text(text.rstrip() + "\n" + "\n".join(missing) + "\n", encoding="utf-8")


def bump_sitemap_index_lastmods(repo_root: Path, lastmod: str) -> None:
    """Refresh every child sitemap lastmod so Google/Bing refetch the index."""
    path = repo_root / "sitemap_index.xml"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    text = re.sub(
        r"(<sitemap>\s*<loc>[^<]+</loc>\s*<lastmod>)[^<]+(</lastmod>)",
        rf"\g<1>{lastmod}\2",
        text,
        flags=re.I,
    )
    path.write_text(text, encoding="utf-8")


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
        "/sitemap-headlines.xml",
        "/sitemap-trending-hot.xml",
        "/news/sitemap.xml",
        "/news/news-sitemap.xml",
        "/trending/sitemap-hot.xml",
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
    homepage_cap = 18

    def _headline_for(loc: str) -> str:
        rel = loc[len(site) :].strip("/")
        page = repo_root / rel / "index.html" if rel else repo_root / "index.html"
        if page.is_file():
            raw = page.read_text(encoding="utf-8", errors="ignore")
            m = re.search(r"<title>(.*?)</title>", raw, re.I | re.S)
            if m:
                title = html.unescape(re.sub(r"\s+", " ", m.group(1))).strip()
                title = re.sub(r"\s*\|\s*Detailz\s*$", "", title, flags=re.I).strip()
                if title:
                    return title[:110]
        slug = loc.rstrip("/").rsplit("/", 1)[-1].replace("-", " ").strip()
        return slug[:90].title() if slug else ""

    def add(loc: str) -> bool:
        if len(links) >= homepage_cap:
            return False
        clean = loc.split("?", 1)[0].rstrip("/")
        if clean in seen or clean in hubs:
            return False
        seen.add(clean)
        label = _headline_for(clean + "/")
        if not label:
            return False
        links.append((clean + "/", label))
        return True

    for rel, limit in (
        ("sitemap-headlines.xml", 12),
        ("trending/sitemap-hot.xml", 6),
        ("news/news-sitemap.xml", 6),
    ):
        path = repo_root / rel
        if not path.is_file():
            continue
        kept = 0
        for loc in parse_sitemap_locs(path):
            if not loc.startswith(site + "/"):
                continue
            if add(loc):
                kept += 1
            if kept >= limit or len(links) >= homepage_cap:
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
    """Rebuild strongest sitemaps, homepage links, IndexNow waves, feeds."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    refresh_root_priority_sitemap(repo_root)
    refresh_homepage_latest(repo_root)
    bump_sitemap_index_lastmods(repo_root, today)
    ensure_sitemap_index_priority(repo_root, today)

    priority_path = repo_root / "sitemap-priority.xml"
    priority_urls = parse_sitemap_locs(priority_path)
    site = SETTINGS.site_url.rstrip("/")
    report: dict = {"priority_url_count": len(priority_urls), "sitemap_ping": {}}
    headline_urls = (
        parse_sitemap_locs(repo_root / "sitemap-headlines.xml")
        if (repo_root / "sitemap-headlines.xml").is_file()
        else []
    )
    hot_urls = (
        parse_sitemap_locs(repo_root / "trending" / "sitemap-hot.xml")
        if (repo_root / "trending" / "sitemap-hot.xml").is_file()
        else []
    )
    full_urls: list[str] = []
    if os.environ.get("INDEXNOW_BLAST_ALL", "1").lower() in ("1", "true", "yes"):
        full_urls = collect_all_site_urls(repo_root, site)

    retries = int(os.environ.get("INDEXNOW_HEADLINE_RETRIES", "2"))
    report["indexnow"] = blast_indexnow_for_ranking(
        site,
        SETTINGS.indexnow_key,
        headline_urls=merge_indexnow_urls(headline_urls, hot_urls),
        priority_urls=merge_indexnow_urls(priority_urls),
        full_site_urls=full_urls,
        headline_retries=retries,
    )
    ping_targets = [
        f"{site}/sitemap_index.xml",
        f"{site}/sitemap-headlines.xml",
        f"{site}/sitemap-priority.xml",
        f"{site}/news/news-sitemap.xml",
        f"{site}/news/sitemap.xml",
        f"{site}/trending/sitemap-hot.xml",
        f"{site}/trending/sitemap.xml",
        f"{site}/trending/sitemap-archive.xml",
        f"{site}/sitemap-trending-hot.xml",
    ]
    report["sitemap_ping"] = ping_sitemaps(ping_targets)
    report["pubsub_trending"] = ping_pubsubhubbub(f"{site}/trending/feed.xml")
    report["pubsub_news"] = ping_pubsubhubbub(f"{site}/news/feed.xml")
    report["headline_count"] = len(headline_urls)
    report["full_site_count"] = len(full_urls)
    return report