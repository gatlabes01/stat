from __future__ import annotations

import html
import json
import re


def faq_to_schema(faq: list[dict]) -> list[dict]:
    return [
        {
            "@type": "Question",
            "name": item["q"],
            "acceptedAnswer": {"@type": "Answer", "text": item["a"]},
        }
        for item in faq
        if item.get("q") and item.get("a")
    ]


def faq_to_html(faq: list[dict], *, section_class: str = "news-faq") -> str:
    if not faq:
        return ""
    items = "".join(
        f"<h3>{html.escape(f['q'])}</h3><p>{html.escape(f['a'])}</p>"
        for f in faq
        if f.get("q")
    )
    if not items:
        return ""
    return (
        f'<section class="{html.escape(section_class)}" aria-label="FAQ">'
        '<h2 id="faq">Quick answers</h2>'
        f"{items}</section>"
    )


def parse_faq_json(raw: str | None) -> list[dict]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    out: list[dict] = []
    for item in data:
        if isinstance(item, dict) and item.get("q"):
            out.append({"q": str(item["q"]).strip(), "a": str(item.get("a") or "").strip()})
    return out


def news_faq_fallback(headline: str) -> list[dict]:
    """Skip generic FAQ blocks; thin Q&A hurts trust more than it helps."""
    return []