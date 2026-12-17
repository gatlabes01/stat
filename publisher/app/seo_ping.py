from __future__ import annotations

import json
import logging
import os
import time
import urllib.parse
import urllib.request
import xml.sax.saxutils as xml_escape
from pathlib import Path

log = logging.getLogger(__name__)

INDEXNOW_POST_ENDPOINTS = (
    "https://api.indexnow.org/IndexNow",
    "https://www.bing.com/indexnow",
    "https://yandex.com/indexnow/indexnow",
    "https://search.seznam.cz/indexnow",
)

PUBSUB_HUBS = (
    "https://pubsubhubbub.appspot.com/",
    "https://pubsubhubbub.superfeedr.com/",
)


def ensure_indexnow_key_file(repo_root: Path, key: str | None) -> Path | None:
    """Write IndexNow verification file at repo root (served as /{key}.txt)."""
    if not key:
        return None
    key_path = repo_root / f"{key}.txt"
    if not key_path.exists() or key_path.read_text(encoding="utf-8").strip() != key:
        key_path.write_text(key + "\n", encoding="utf-8")
    return key_path


def ping_sitemap(sitemap_url: str) -> dict:
    """Tell Google/Bing to recrawl a sitemap after a publish."""
    results: dict[str, str] = {}
    for name, base in (
        ("google", "https://www.google.com/ping?sitemap="),
        ("bing", "https://www.bing.com/ping?sitemap="),
    ):
        url = base + urllib.parse.quote(sitemap_url, safe="")
        try:
            with urllib.request.urlopen(url, timeout=20) as resp:
                results[name] = f"ok:{resp.status}"
        except Exception as exc:
            log.warning("%s sitemap ping failed: %s", name, exc)
            results[name] = f"error:{exc}"
    return results


def ping_sitemaps(urls: list[str]) -> dict:
    out: dict[str, str] = {}
    for loc in urls:
        if not loc:
            continue
        label = loc.rsplit("/", 1)[-1] or loc
        for k, v in ping_sitemap(loc).items():
            out[f"{label}_{k}"] = v
    return out


def parse_sitemap_locs(sitemap_path: Path) -> list[str]:
    try:
        text = sitemap_path.read_text(encoding="utf-8")
    except OSError:
        return []
    import re

    return re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", text, flags=re.I)


def merge_indexnow_urls(*groups: list[str] | None) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for group in groups:
        if not group:
            continue
        for url in group:
            u = (url or "").strip()
            if not u or u in seen:
                continue
            seen.add(u)
            out.append(u)
            if len(out) >= 10000:
                return out
    return out


def submit_indexnow_batched(
    site_host: str, key: str, url_list: list[str], *, chunk_size: int = 10000
) -> dict:
    """Send every URL to Bing/Yandex IndexNow in 10k chunks (Google uses sitemaps)."""
    if not key or not url_list:
        return {"skipped": "no_key_or_urls", "batches": 0}
    unique = merge_indexnow_urls(url_list)
    batches: list[dict] = []
    for i in range(0, len(unique), chunk_size):
        chunk = unique[i : i + chunk_size]
        batches.append(submit_indexnow(site_host, key, chunk))
    return {"total_urls": len(unique), "batches": len(batches), "results": batches}


def collect_all_site_urls(repo_root: Path, site_url: str) -> list[str]:
    site = site_url.rstrip("/")
    paths = [
        "sitemap-headlines.xml",
        "sitemap-priority.xml",
        "news/news-sitemap.xml",
        "news/sitemap.xml",
        "sitemap-trending-hot.xml",
        "trending/sitemap-hot.xml",
        "trending/sitemap.xml",
        "trending/sitemap-archive.xml",
        "post-sitemap.xml",
        "page-sitemap.xml",
        "category-sitemap.xml",
        "post_tag-sitemap.xml",
    ]
    headline_first = parse_sitemap_locs(repo_root / "sitemap-headlines.xml")
    urls: list[str] = []
    for rel in paths:
        p = repo_root / rel
        if p.is_file():
            urls.extend(parse_sitemap_locs(p))
    return merge_indexnow_urls(
        headline_first,
        urls,
        [site + "/", site + "/news/", site + "/trending/"],
    )


def blast_indexnow_for_ranking(
    site_url: str,
    key: str | None,
    *,
    headline_urls: list[str],
    priority_urls: list[str],
    full_site_urls: list[str],
    headline_retries: int = 2,
) -> dict:
    """Headline URLs first (Bing/IndexNow), then priority, then full-site batches."""
    site = site_url.rstrip("/")
    report: dict = {"headline_waves": [], "priority": {"skipped": True}, "full_site": {"skipped": True}}
    if not key:
        return report
    headlines = merge_indexnow_urls(headline_urls)
    if headlines:
        for attempt in range(max(1, headline_retries)):
            wave = submit_indexnow(site, key, headlines)
            wave["attempt"] = attempt + 1
            report["headline_waves"].append(wave)
            if attempt + 1 < headline_retries:
                time.sleep(1.5)
    priority = merge_indexnow_urls(headlines, priority_urls)
    if priority:
        report["priority"] = submit_indexnow(site, key, priority)
        time.sleep(1.0)
    if full_site_urls:
        report["full_site"] = submit_indexnow_batched(site, key, full_site_urls)
    return report


def submit_indexnow(site_host: str, key: str, url_list: list[str]) -> dict:
    """Notify search engines via IndexNow (optional INDEXNOW_KEY on site root)."""
    if not key or not url_list:
        return {"skipped": "no_key_or_urls"}
    host = site_host.replace("https://", "").replace("http://", "").strip("/")
    unique = merge_indexnow_urls(url_list)
    payload = {
        "host": host,
        "key": key,
        "keyLocation": f"https://{host}/{key}.txt",
        "urlList": unique,
    }
    data = json.dumps(payload).encode("utf-8")
    results: dict[str, str | int] = {"count": len(unique)}
    for endpoint in INDEXNOW_POST_ENDPOINTS:
        req = urllib.request.Request(
            endpoint,
            data=data,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                results[endpoint] = resp.status
        except Exception as exc:
            log.warning("IndexNow %s failed: %s", endpoint, exc)
            results[endpoint] = str(exc)
    return results


def ping_pubsubhubbub(feed_url: str) -> dict:
    """Ping WebSub hubs so feed readers (including Google) see updates immediately."""
    if not feed_url:
        return {"skipped": "no_feed"}
    results: dict[str, str] = {}
    body = urllib.parse.urlencode(
        {
            "hub.mode": "publish",
            "hub.url": feed_url,
        }
    ).encode("utf-8")
    for hub in PUBSUB_HUBS:
        req = urllib.request.Request(
            hub,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                results[hub] = f"ok:{resp.status}"
        except Exception as exc:
            log.warning("PubSubHubbub %s failed: %s", hub, exc)
            results[hub] = f"error:{exc}"
    return results


def notify_instant_news_release(
    *,
    site_url: str,
    indexnow_key: str | None,
    article_urls: list[str],
    feed_url: str,
    sitemap_urls: list[str],
    deploy_wait_seconds: float = 45.0,
    retry_attempts: int = 2,
) -> dict:
    """
    After git push + Pages deploy: blast new URLs to IndexNow, RSS hubs, and sitemaps.
    Retries article URLs so crawlers hit live HTML.
    """
    site = site_url.rstrip("/")
    fresh = merge_indexnow_urls(article_urls)
    feed = feed_url or f"{site}/news/feed.xml"
    ping_pack = list(sitemap_urls)
    ping_pack.append(feed)

    report: dict = {
        "breaking_url_count": len(fresh),
        "indexnow_priority": {"skipped": True},
        "indexnow_retry": [],
        "pubsub": ping_pubsubhubbub(feed),
        "sitemap_ping": {},
    }

    if indexnow_key and fresh:
        priority = merge_indexnow_urls(fresh, [feed], ping_pack[:3])
        report["indexnow_priority"] = submit_indexnow(site, indexnow_key, priority)

        wait = max(0.0, float(deploy_wait_seconds))
        if wait and retry_attempts > 0:
            time.sleep(wait)
        for attempt in range(max(0, retry_attempts)):
            retry_urls = merge_indexnow_urls(fresh, [feed])
            if not retry_urls:
                break
            result = submit_indexnow(site, indexnow_key, retry_urls)
            report["indexnow_retry"].append({"attempt": attempt + 1, **result})

    if indexnow_key and not fresh:
        report["indexnow_full"] = submit_indexnow(site, indexnow_key, merge_indexnow_urls(ping_pack))

    report["sitemap_ping"] = ping_sitemaps(ping_pack)
    return report


def escape_xml_text(text: str) -> str:
    return xml_escape.escape(text or "")