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
    return int(os.environ.get("HOT_TRAFFIC_SCORE", "2500"))


def _primary_angle(keyword: str, news_titles: list[str]) -> str:
    """Keyword-first title for high-volume Trends queries."""
    subj = smart_display(keyword)
    if news_titles:
        angle = _short_angle(news_titles[0], 10)
        base = f"{subj}: {angle}"
        return base if len(base) <= 72 else f"{subj}: {angle[:52].rsplit(' ', 1)[0]}"
    return f"{subj} news today"


def _secondary_angle(keyword: str, news_titles: list[str]) -> str:
    """Title for the follow-up query, not the headline every outlet already ranks for."""
    subj = smart_display(keyword)
    primary = _clean_news_line(news_titles[0]).lower() if news_titles else ""
    for title in news_titles[1:]:
        angle = _short_angle(title, 8)
        if angle and angle.lower() not in primary:
            base = f"{subj}: {angle}"
            return base if len(base) <= 70 else f"{subj}: {angle[:48].rsplit(' ', 1)[0]}"
    return f"{subj} follow-up"


def human_seo_title(keyword: str, news_titles: list[str]) -> str:
    suffix = " | Detailz"
    base = _secondary_angle(keyword, news_titles)
    limit = 60 - len(suffix)
    if len(base) > limit:
        base = base[:limit].rsplit(" ", 1)[0]
    return f"{base}{suffix}"


def human_h1(keyword: str, news_titles: list[str]) -> str:
    return _secondary_angle(keyword, news_titles)


def human_list_title(keyword: str, news_titles: list[str]) -> str:
    return _secondary_angle(keyword, news_titles)


def human_meta_description(keyword: str, news_titles: list[str]) -> str:
    subj = smart_display(keyword)
    if len(news_titles) > 1:
        text = f"Beyond the main headline on {subj}: {_clean_news_line(news_titles[1])}"
    elif news_titles:
        text = f"What the follow-up reports add about {subj}."
    else:
        text = f"What else is being reported about {subj}."
    return re.sub(r"\s+", " ", text)[:160]


def human_list_deck(keyword: str, news_titles: list[str]) -> str:
    """Visible lede matches the secondary query, then names the main headline."""
    subj = smart_display(keyword)
    if len(news_titles) > 1:
        text = (
            f"What else is being reported about {subj}: {_clean_news_line(news_titles[1])} "
            f"The main headline was {_clean_news_line(news_titles[0])}."
        )
    elif news_titles:
        text = f"What the reports add about {subj}. The main headline: {_clean_news_line(news_titles[0])}."
    else:
        text = f"What else is being reported about {subj}."
    return re.sub(r"\s+", " ", text)[:300]


def human_hot_seo_title(keyword: str, news_titles: list[str]) -> str:
    suffix = " | Detailz"
    subj = smart_display(keyword)
    base = f"{subj} Trending News"
    limit = 60 - len(suffix)
    if len(base) > limit:
        base = subj[:limit].rsplit(" ", 1)[0]
    return f"{base}{suffix}"


def human_hot_meta_description(keyword: str, news_titles: list[str]) -> str:
    subj = smart_display(keyword)
    if news_titles:
        text = f"{subj} trending now. Latest: {_clean_news_line(news_titles[0])}"
        if len(news_titles) > 1:
            text += f" Also: {_clean_news_line(news_titles[1])[:60]}."
    else:
        text = f"{subj} is trending — live roundup of what major outlets report."
    return re.sub(r"\s+", " ", text)[:160]


def human_hot_list_deck(keyword: str, news_titles: list[str]) -> str:
    subj = smart_display(keyword)
    if news_titles:
        text = (
            f"{subj} is among today's hot searches. Top headline: {_clean_news_line(news_titles[0])}."
        )
        if len(news_titles) > 1:
            text += f" Also in the news: {_clean_news_line(news_titles[1])}."
    else:
        text = f"{subj} — what people are searching right now, with linked reporting."
    return re.sub(r"\s+", " ", text)[:300]


def apply_polished_titles(topic: dict) -> dict:
    kw = topic.get("keyword") or ""
    news = _news_titles_from_topic(topic)
    hot = int(topic.get("traffic_score") or 0) >= hot_traffic_threshold()
    if hot:
        topic["display_title"] = _primary_angle(kw, news)
        topic["h1"] = _primary_angle(kw, news)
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