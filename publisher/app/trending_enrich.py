from __future__ import annotations

import html
import json
import logging
import re
from typing import Any

import httpx

from app.config import SETTINGS
from app.trending_rss import TrendItem, TrendNewsItem
from app.trending_titles import apply_polished_titles, hot_traffic_threshold, smart_display
from app.voice import voice_prompt_section

logger = logging.getLogger(__name__)

TARGET_WORDS = 480
TARGET_MIN = 400
TARGET_MAX = 620


def trending_system_prompt() -> str:
    return f"""You write a Detailz roundup of what major outlets are reporting on this topic.

{voice_prompt_section()}

Goal: rank for the follow-up search, not the primary headline. The first outlet headline is already ranking. This page answers the next question a reader types: what else was reported, who else is involved, what is still unclear.

Rules:
- Use ALL provided headlines. Name each outlet.
- Use ONLY facts implied by those headlines. No invented quotes, scores, dates, or drama.
- The H1 and first sentence must NOT repeat the first headline. Lead with the second report or with what the accounts disagree on.
- Structure: (1) the follow-up, (2) the original headline only as a cited source, (3) where later reports add a fact, (4) what is still unconfirmed.
- Never mention Google, search volume, trending, AI, or "people are searching".
- Banned phrases: rundown, news cycle, catch up quickly, smart move, traction, puzzle pieces.
- Use the display keyword naturally at least twice.
- Word count {TARGET_MIN}–{TARGET_MAX}.
Return JSON:
  paragraphs: 6–10 strings,
  keywords: 5–8 lowercase phrases,
  faq: 2–3 Q&As that a reader would actually ask, answered only from the headlines.
"""


def _word_count(text: str) -> int:
    return len(re.findall(r"\w+", text))


def _keyword_label(keyword: str) -> str:
    return smart_display(keyword)


def count_keyword_mentions(paragraphs: list[str], keyword: str) -> int:
    name = _keyword_label(keyword)
    blob = " ".join(paragraphs)
    raw = (keyword or "").strip()
    n = len(re.findall(re.escape(name), blob, flags=re.IGNORECASE))
    if raw and raw.lower() != name.lower():
        n += len(re.findall(re.escape(raw), blob, flags=re.IGNORECASE))
    return n


def trim_keyword_mentions(paragraphs: list[str], keyword: str, maximum: int = 3) -> list[str]:
    name = _keyword_label(keyword)
    excess = count_keyword_mentions(paragraphs, keyword) - maximum
    if excess <= 0:
        return paragraphs
    out: list[str] = []
    for p in paragraphs:
        if excess <= 0:
            out.append(p)
            continue
        hits = len(re.findall(re.escape(name), p, flags=re.IGNORECASE))
        if hits == 0 and keyword.lower() != name.lower():
            hits = len(re.findall(re.escape(keyword), p, flags=re.IGNORECASE))
        while excess > 0 and hits > 0:
            p = re.sub(re.escape(name), "the story", p, count=1, flags=re.IGNORECASE)
            if keyword.lower() != name.lower():
                p = re.sub(re.escape(keyword), "the story", p, count=1, flags=re.IGNORECASE)
            excess -= 1
            hits -= 1
        out.append(p)
    return out


def add_keyword_mentions(paragraphs: list[str], keyword: str, minimum: int = 2) -> list[str]:
    need = minimum - count_keyword_mentions(paragraphs, keyword)
    if need <= 0:
        return paragraphs
    name = _keyword_label(keyword)
    inserts = [
        f"Reports on {name} line up on the same facts, even when the headlines differ.",
        f"Coverage of {name} has picked up across sports and news desks in the last day.",
    ]
    result = list(paragraphs)
    pos = min(1, len(result))
    for line in inserts[:need]:
        result.insert(pos, line)
        pos += 2
    return result


def enforce_keyword_density(paragraphs: list[str], keyword: str) -> list[str]:
    """Ensure the topic name appears. Never replace it inside quoted headlines."""
    return add_keyword_mentions(paragraphs, keyword, minimum=2)


def _strip_google_jargon(text: str) -> str:
    bad = (
        r"\b(spiking on google|google trends|search volume|people are searching|"
        r"trending on google|jumped on google|u\.s\. searches)\b"
    )
    return re.sub(bad, "", text, flags=re.I)


def _fallback_paragraphs(item: TrendItem) -> list[str]:
    name = _keyword_label(item.keyword)
    paras: list[str] = []
    hot = item.traffic_score >= hot_traffic_threshold()

    if item.news:
        lead = item.news[0]
        later = item.news[1] if len(item.news) > 1 else None
        if hot:
            paras.append(
                f"{name} is driving heavy search interest right now. "
                f"The lead report, from {lead.source or 'the first outlet'}: "
                f"“{_strip_google_jargon(lead.title).rstrip('.')}.”"
            )
            if later and later.title:
                paras.append(
                    f"More on {name}: {_strip_google_jargon(later.title).rstrip('.')}."
                    + (f" ({later.source})" if later.source else "")
                )
        elif later and later.title:
            paras.append(
                f"The follow-up on {name} is {_strip_google_jargon(later.title).rstrip('.')}."
                + (f" ({later.source})" if later.source else "")
            )
            paras.append(
                f"The main headline, from {lead.source or 'the first report'}: "
                f"“{_strip_google_jargon(lead.title).rstrip('.')}.”"
            )
        else:
            paras.append(
                f"The main headline, from {lead.source or 'the first report'}: "
                f"“{_strip_google_jargon(lead.title).rstrip('.')}.”"
            )
        quoted = item.news[2:5] if later and later.title else item.news[1:5]
        for n in quoted:
            if not n.title:
                continue
            label = n.source or "Another outlet"
            paras.append(f"{label}: “{_strip_google_jargon(n.title).rstrip('.')}.”")
        paras.append(
            f"Those are the named reports on {name}, led by "
            f"“{_strip_google_jargon(lead.title).rstrip('.')}.”"
        )
    else:
        paras.append(
            f"Outlets have not filed a headline that clearly matches {name} yet."
        )
        paras.append(
            f"When a story actually about {name} lands, this page will lead with that report."
        )

    paras = [_strip_google_jargon(p) for p in paras if p.strip()]
    return enforce_keyword_density(paras, item.keyword)


def _faq_fallback(keyword: str, news=None) -> list[dict[str, str]]:
    """Answers quote the stored headlines so pages are not copies of each other."""
    name = _keyword_label(keyword)
    titles: list[str] = []
    if isinstance(news, list):
        for item in news[:4]:
            if isinstance(item, dict):
                title = (item.get("title") or "").strip()
                source = (item.get("source") or "").strip()
            else:
                title = (getattr(item, "title", "") or "").strip()
                source = (getattr(item, "source", "") or "").strip()
            title = _strip_google_jargon(title).strip()
            if title:
                titles.append(f"{source}: {title}" if source else title)
    lead = titles[0] if titles else f"No outlet has filed a clear headline for {name} yet."
    rest = " ".join(titles[1:]) if len(titles) > 1 else lead
    return [
        {"q": f"What is the latest on {name}?", "a": lead[:500]},
        {"q": f"What else is being reported about {name}?", "a": rest[:500]},
    ]


def _faq_to_schema(faq: list[dict[str, str]]) -> list[dict]:
    return [
        {
            "@type": "Question",
            "name": item["q"],
            "acceptedAnswer": {"@type": "Answer", "text": item["a"]},
        }
        for item in faq
        if item.get("q") and item.get("a")
    ]


def _faq_to_html(faq: list[dict[str, str]]) -> str:
    if not faq:
        return ""
    items = "".join(
        f"<h3>{html.escape(f['q'])}</h3><p>{html.escape(f['a'])}</p>" for f in faq if f.get("q")
    )
    return f'<section class="trending-faq" aria-label="FAQ"><h2 id="faq">Background</h2>{items}</section>'


def _paragraphs_to_html(paragraphs: list[str], image_url: str | None, keyword: str) -> str:
    name = smart_display(keyword)
    parts = [f"<p>{html.escape(_strip_google_jargon(p))}</p>" for p in paragraphs if p.strip()]
    if image_url:
        alt = html.escape(f"{name} — news photo")
        parts.insert(
            1,
            f'<figure class="wp-block-image size-large"><img src="{html.escape(image_url, quote=True)}" '
            f'alt="{alt}" loading="eager" decoding="async"></figure>',
        )
    return "\n".join(parts)


def _call_llm(item: TrendItem) -> dict[str, Any]:
    context = {
        "keyword": item.keyword,
        "display_name": smart_display(item.keyword),
        "news": [{"title": n.title, "source": n.source, "url": n.url} for n in item.news[:8]],
        "target_words": TARGET_WORDS,
    }
    body = {
        "model": SETTINGS.openai_model,
        "temperature": 0.5,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": trending_system_prompt()},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
        ],
    }
    url = f"{SETTINGS.openai_base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {SETTINGS.openai_api_key}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=120.0) as client:
        response = client.post(url, headers=headers, json=body)
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
    return json.loads(content)


def compose_article_html(item: TrendItem, image_url: str | None) -> tuple[str, list[dict], list[str]]:
    if SETTINGS.openai_api_key:
        try:
            data = _call_llm(item)
            paragraphs = data.get("paragraphs") or _fallback_paragraphs(item)
            faq = data.get("faq") or _faq_fallback(item.keyword, item.news)
            kw_list = data.get("keywords") or []
        except Exception as exc:
            logger.warning("LLM trending enrich failed: %s", exc)
            paragraphs = _fallback_paragraphs(item)
            faq = _faq_fallback(item.keyword, item.news)
            kw_list = []
    else:
        paragraphs = _fallback_paragraphs(item)
        faq = _faq_fallback(item.keyword, item.news)
        kw_list = []

    paragraphs = enforce_keyword_density(paragraphs, item.keyword)
    body_html = _paragraphs_to_html(paragraphs, image_url, item.keyword)
    body_html += _faq_to_html(faq)
    sources = [{"title": n.title, "url": n.url, "source": n.source} for n in item.news[:5]]
    if sources:
        links = " ".join(
            f'<a href="{html.escape(s["url"], quote=True)}" rel="noopener noreferrer">'
            f'{html.escape(s["source"] or s["title"])}</a>'
            for s in sources
            if s.get("url")
        )
        body_html += f'<p class="trending-sources"><strong>Sources:</strong> {links}</p>'
    return body_html, faq, kw_list


def topic_to_trend_item(topic: dict) -> TrendItem:
    news: list[TrendNewsItem] = []
    try:
        for s in json.loads(topic.get("source_links") or "[]"):
            news.append(
                TrendNewsItem(
                    title=s.get("title") or "",
                    url=s.get("url") or "",
                    source=s.get("source") or "",
                    picture="",
                )
            )
    except json.JSONDecodeError:
        pass
    return TrendItem(
        keyword=topic.get("keyword") or "",
        approx_traffic=topic.get("approx_traffic") or "",
        traffic_score=int(topic.get("traffic_score") or 0),
        pub_date=topic.get("trend_pub_date") or "",
        picture=topic.get("image_url") or "",
        picture_source="",
        news=news,
    )


def refresh_topic_body(topic: dict) -> dict:
    """Rebuild body from stored Trends headlines (runs on every export)."""
    item = topic_to_trend_item(topic)
    img = topic.get("image_url")
    body_html, faq, kw_list = compose_article_html(item, img)
    topic["article_body"] = body_html
    topic["faq_json"] = json.dumps(faq, ensure_ascii=False)
    topic["faq_schema"] = _faq_to_schema(faq)
    extra = ", ".join(kw_list) if kw_list else ""
    topic["seo_keywords"] = ", ".join(
        dict.fromkeys([topic.get("keyword") or "", *(extra.split(", ") if extra else [])])
    )[:500]
    return apply_polished_titles(topic)


def build_article(item: TrendItem, image_url: str | None) -> dict[str, Any]:
    body_html, faq, kw_list = compose_article_html(item, image_url)
    seo_keywords = ", ".join(dict.fromkeys([item.keyword, *[str(k) for k in kw_list if k]]))[:500]
    out = {
        "seo_title": "",
        "h1": "",
        "meta_description": "",
        "article_body": body_html,
        "source_links": json.dumps(
            [{"title": n.title, "url": n.url, "source": n.source} for n in item.news[:5]],
            ensure_ascii=False,
        ),
        "faq_json": json.dumps(faq, ensure_ascii=False),
        "seo_keywords": seo_keywords,
        "keyword": item.keyword,
        "approx_traffic": item.approx_traffic,
    }
    return apply_polished_titles(out)