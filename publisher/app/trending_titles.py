from __future__ import annotations

import json
import os
import re

from app.htmltext import decode_html_text

_ACRONYMS = {
    "us", "uk", "uae", "nfl", "nba", "mlb", "nhl", "ncaa", "gta", "tmz", "cia", "fbi",
    "ai", "usa", "utep", "vcu",
}
_SMALL = {"a", "an", "the", "and", "or", "for", "of", "in", "on", "at", "to", "vs", "v"}


def smart_display(keyword: str) -> str:
    raw = re.sub(r"\s+", " ", decode_html_text(keyword or "").strip())
    if not raw:
        return "This Topic"
    if raw.lower() in ("x men", "x-men"):
        return "X-Men"
    if raw.lower() == "utep basketball":
        return "UTEP Basketball"
    parts = raw.split()
    out: list[str] = []
    for i, w in enumerate(parts):
        low = w.lower()
        if low in _ACRONYMS:
            out.append(w.upper() if len(w) <= 5 else w.title())
        elif low in _SMALL and i > 0:
            out.append(low)
        else:
            out.append(w.capitalize() if w.islower() else w)
    return " ".join(out)


def _news_titles_from_topic(topic: dict) -> list[str]:
    try:
        items = json.loads(topic.get("source_links") or "[]")
        return [str(x["title"]).strip() for x in items if x.get("title")]
    except (json.JSONDecodeError, TypeError, KeyError):
        return []


def _clean_news_line(title: str) -> str:
    t = decode_html_text(title)
    t = re.sub(r"\s+", " ", t.strip())
    t = re.split(r"\s*\|\s*", t)[0]
    return t.strip(" .")


def _short_angle(news_title: str, max_words: int = 9) -> str:
    t = _clean_news_line(news_title)
    words = t.split()
    if len(words) > max_words:
        t = " ".join(words[:max_words]).rstrip(",;:") + "…"
    return t


def hot_traffic_threshold() -> int:
    return int(os.environ.get("HOT_TRAFFIC_SCORE", "1200"))


def _second_headline_angle(keyword: str, news_titles: list[str]) -> str:
    """Clickable second-read angle: follow-up headline, not the one everyone saw."""
    subj = smart_display(keyword)
    primary = _clean_news_line(news_titles[0]).lower() if news_titles else ""
    for title in news_titles[1:]:
        angle = _short_angle(title, 9)
        if angle and angle.lower() not in primary:
            base = f"{subj}: {angle}"
            return base if len(base) <= 72 else f"{subj}: {_short_angle(title, 6)}"
    if news_titles:
        return f"{subj}: what the next reports say"
    return f"{subj}: second-read roundup"


def _hot_list_angle(keyword: str, news_titles: list[str]) -> str:
    """SERP line 1: keyword + urgency for trending queries."""
    subj = smart_display(keyword)
    if news_titles:
        hook = _short_angle(news_titles[0], 8)
        base = f"{subj} update — {hook}"
        return base if len(base) <= 72 else f"{subj} trending: {hook}"
    return f"{subj} — live second-read on Detailz"


def _seo_title_pack(base: str, *, hot: bool) -> str:
    suffix = " | Detailz"
    if hot and "Detailz" not in base:
        extra = " | Detailz"
    else:
        extra = suffix
    limit = 60 - len(extra)
    if len(base) > limit:
        base = base[:limit].rsplit(" ", 1)[0]
    return f"{base}{extra}"


def human_seo_title(keyword: str, news_titles: list[str]) -> str:
    subj = smart_display(keyword)
    base = f"What happened next on {subj}"
    if len(news_titles) > 1:
        snippet = _short_angle(news_titles[1], 4)
        alt = f"{subj}: {snippet}"
        if len(alt) <= 52:
            base = alt
    return _seo_title_pack(base, hot=False)


def human_h1(keyword: str, news_titles: list[str]) -> str:
    return _second_headline_angle(keyword, news_titles)


def human_list_title(keyword: str, news_titles: list[str]) -> str:
    return _second_headline_angle(keyword, news_titles)


def human_meta_description(keyword: str, news_titles: list[str]) -> str:
    subj = smart_display(keyword)
    if len(news_titles) > 1:
        text = (
            f"Missed the full story on {subj}? Detailz links the second wave—"
            f"starting with: {_clean_news_line(news_titles[1])}"
        )
    elif news_titles:
        text = (
            f"After the lead headline on {subj}, read what other outlets added—"
            f"every source linked on Detailz."
        )
    else:
        text = f"The second read on {subj}: more reporting, one page, all sources linked."
    return re.sub(r"\s+", " ", text)[:160]


def human_list_deck(keyword: str, news_titles: list[str]) -> str:
    subj = smart_display(keyword)
    if len(news_titles) > 1:
        text = (
            f"Second-read on {subj}: {_clean_news_line(news_titles[1])} "
            f"(Lead was: {_clean_news_line(news_titles[0])}.) Tap through for every linked outlet."
        )
    elif news_titles:
        text = (
            f"Detailz second-read on {subj}. Lead headline: {_clean_news_line(news_titles[0])} "
            f"— open for more sources and context."
        )
    else:
        text = f"Detailz second-read roundup on {subj} — more angles, linked reporting."
    return re.sub(r"\s+", " ", text)[:300]


def human_hot_seo_title(keyword: str, news_titles: list[str]) -> str:
    subj = smart_display(keyword)
    return _seo_title_pack(f"{subj} — what to read next", hot=True)


def human_hot_meta_description(keyword: str, news_titles: list[str]) -> str:
    subj = smart_display(keyword)
    if news_titles:
        text = (
            f"{subj} is exploding in search. Detailz is your second read—"
            f"lead: {_clean_news_line(news_titles[0])[:70]}"
        )
        if len(news_titles) > 1:
            text += f" Plus: {_clean_news_line(news_titles[1])[:40]}."
    else:
        text = f"Trending now: {subj}. Detailz rounds up the next reports people click after the headline."
    return re.sub(r"\s+", " ", text)[:160]


def human_hot_list_deck(keyword: str, news_titles: list[str]) -> str:
    subj = smart_display(keyword)
    if news_titles:
        text = (
            f"Hot search: {subj}. Open Detailz for the second wave after "
            f"“{_clean_news_line(news_titles[0])[:80]}”"
        )
        if len(news_titles) > 1:
            text += f" — including {_clean_news_line(news_titles[1])[:60]}."
    else:
        text = f"{subj} is trending. Detailz collects the follow-up reads in one place."
    return re.sub(r"\s+", " ", text)[:300]


def apply_polished_titles(topic: dict) -> dict:
    kw = topic.get("keyword") or ""
    news = _news_titles_from_topic(topic)
    hot = int(topic.get("traffic_score") or 0) >= hot_traffic_threshold()
    if hot:
        topic["display_title"] = _hot_list_angle(kw, news)
        topic["h1"] = _hot_list_angle(kw, news)
        topic["seo_title"] = human_hot_seo_title(kw, news)
        topic["meta_description"] = human_hot_meta_description(kw, news)
        topic["list_deck"] = human_hot_list_deck(kw, news)
    else:
        topic["display_title"] = human_list_title(kw, news)
        topic["h1"] = human_h1(kw, news)
        topic["seo_title"] = human_seo_title(kw, news)
        topic["meta_description"] = human_meta_description(kw, news)
        topic["list_deck"] = human_list_deck(kw, news)
    topic["meta_description_short"] = topic["meta_description"][:300]
    return topic