from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from app.compose import compose_tmz_html
from app.faq_util import faq_to_html, news_faq_fallback
from app.htmltext import decode_html_text
from app.config import SETTINGS
from app.database import connect, get_story_by_id
from app.images import cache_story_images
from app.slug import unique_slug
from app.tmz_parse import parse_tmz_article
from app.voice import voice_prompt_section

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = f"""You write a Detailz news article from a TMZ source. The page must NOT read like TMZ.

{voice_prompt_section()}

Goal: Detailz is the best second-read in search — the link people click after the TMZ headline. Win the follow-up query: what happened next, reactions, timeline, or the detail under the lead.

Rules:
- Invent no quotes, numbers, dates, charges, or events. If the source does not say it, omit it.
- Do not copy TMZ sentences, punchlines, or headline wording.
- Open with a calm lede that states what happened, who, and when.
- Then walk through the facts in your own order (not TMZ paragraph-for-paragraph).
- End with why a reader should care, using only facts already in the source.
- Name other outlets only if the source names them.
- 6–10 short paragraphs. Voice: skeptical-but-fair, not TMZ slang.
Return JSON:
- h1: the follow-up question or secondary fact, under 80 characters, not the TMZ title and not a light rephrase of it
- seo_title: under 60 characters; promise the second read (update, what happened next, what we know now), may end with | Detailz
- meta_description: under 160 characters; hook clicks ("Missed the full story?", "every source linked") — still factual, no clickbait lies
- paragraphs: 6–10 original paragraphs
- why_it_matters: 1–2 sentences of context from the facts
- image_alts: optional short alts, one per image
- keywords: 5–8 lowercase phrases
- faq: 2–3 objects with "q" and "a"; answers only from source facts; conversational questions a reader might search
"""


def _truncate(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rsplit(" ", 1)[0] + "…"


def _strip_html(text: str) -> str:
    return decode_html_text(re.sub(r"<[^>]+>", "", text)).strip()


def _tmz_title(row, parsed) -> str:
    if parsed and parsed.headline:
        return decode_html_text(parsed.headline).strip()
    return decode_html_text(row["title"] or row["source_title"] or "").strip()


def _tmz_description(row, parsed, title: str) -> str:
    raw = row["summary"] or ""
    if raw:
        return _truncate(_strip_html(raw), 320)
    if parsed and parsed.paragraphs:
        return _truncate(parsed.paragraphs[0], 320)
    return title


def _light_touch(paragraphs: list[str]) -> list[str]:
    """No API: keep TMZ wording, normalize spacing only."""
    out: list[str] = []
    for p in paragraphs:
        p = re.sub(r"\s+", " ", p).strip()
        if p and not p.endswith((".", "!", "?")):
            p += "."
        out.append(p)
    return out


def _call_llm(paragraphs: list[str], image_count: int, tmz_title: str) -> dict[str, Any]:
    if not SETTINGS.openai_api_key:
        return {"paragraphs": _light_touch(paragraphs), "image_alts": [], "keywords": []}

    payload = {
        "tmz_title": tmz_title,
        "source_paragraphs": paragraphs,
        "image_count": image_count,
        "instruction": "Write an original Detailz article. Do not reuse the TMZ title or sentences.",
    }
    body = {
        "model": SETTINGS.openai_model,
        "temperature": 0.55,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": json.dumps(payload, ensure_ascii=False),
            },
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
    data = json.loads(content)
    out = [p.strip() for p in (data.get("paragraphs") or []) if str(p).strip()]
    if len(out) < 3:
        data["paragraphs"] = _light_touch(paragraphs)
    else:
        data["paragraphs"] = out
    return data


def _body_plain_words(body: str) -> int:
    text = re.sub(r"<[^>]+>", " ", body or "")
    return len(re.findall(r"\w+", text))


def _needs_reenrich(row) -> bool:
    body = row["article_body"] or ""
    if "Here's the latest:" in body or "Breaking it down:" in body:
        return True
    if "why-it-matters" not in body or "news-faq" not in body:
        return True
    if row["faq_json"] is None and "news-faq" not in body:
        return True
    source = (row["source_title"] or "").strip().lower()
    seo = (row["seo_title"] or "").strip().lower()
    h1 = (row["title"] or "").strip().lower()
    if source and seo and source == seo:
        return True
    if source and h1 and source == h1:
        return True
    if _body_plain_words(body) < 120:
        return True
    if "The lead paragraphs quote the outlet headlines" in body:
        return True
    if "Taken together, the reporting" in body and "same facts, named sources" in body:
        return True
    return False


def _is_complete(row) -> bool:
    if row["status"] != "published" or not row["article_body"]:
        return False
    if row["images_json"] is None:
        return False
    if _needs_reenrich(row):
        return False
    try:
        imgs = json.loads(row["images_json"])
    except json.JSONDecodeError:
        return False
    body = row["article_body"] or ""
    if imgs and "wp-block-image" not in body and "article-photo" not in body:
        return False
    return True


def enrich_story_record(story_id: int) -> str:
    conn = connect()
    row = get_story_by_id(conn, story_id)
    if not row:
        conn.close()
        return "skipped"
    if _is_complete(row):
        conn.close()
        return "skipped"

    parsed = parse_tmz_article(row["link"])
    tmz_title = _tmz_title(row, parsed)
    meta_description = _tmz_description(row, parsed, tmz_title)

    if not parsed:
        parsed_paras = [_strip_html(row["summary"] or tmz_title)]
        images_meta: list[dict] = []
        layout: list[tuple[int, int]] = []
        if row["image_url"]:
            images_meta = [{"url": row["image_url"], "credit": None, "alt": tmz_title}]
            layout = [(0, 0)]
    else:
        parsed_paras = parsed.paragraphs
        images_meta = [
            {"url": img.url, "credit": img.credit, "alt": tmz_title}
            for img in parsed.images
        ]
        layout = parsed.image_after_paragraph

    slug = row["slug"] or unique_slug(conn, tmz_title)

    try:
        result = _call_llm(parsed_paras, len(images_meta), tmz_title)
        body_paras = result.get("paragraphs") or _light_touch(parsed_paras)
        display_h1 = decode_html_text(result.get("h1") or tmz_title)
        seo_title = decode_html_text(result.get("seo_title") or display_h1)
        if seo_title.strip().lower() == tmz_title.strip().lower():
            seo_title = _truncate(display_h1, 48).rstrip()
            if not seo_title.lower().endswith("detailz"):
                seo_title = f"{seo_title} | Detailz"
        meta_description = decode_html_text(
            result.get("meta_description") or meta_description
        )
        why = decode_html_text(result.get("why_it_matters") or "")

        faq_raw = result.get("faq") or []
        faq_list: list[dict[str, str]] = []
        if isinstance(faq_raw, list):
            for item in faq_raw:
                if isinstance(item, dict) and item.get("q"):
                    faq_list.append(
                        {
                            "q": decode_html_text(str(item["q"])),
                            "a": decode_html_text(str(item.get("a") or "")),
                        }
                    )
        if len(faq_list) < 2:
            faq_list = news_faq_fallback(display_h1)

        for i, img in enumerate(images_meta):
            alts = result.get("image_alts") or []
            img["alt"] = alts[i] if i < len(alts) else display_h1

        cached = cache_story_images(slug, images_meta)
        if not cached and images_meta:
            cached = [{**img, "local_url": img["url"], "cached": False} for img in images_meta]

        article_body = compose_tmz_html(
            body_paras,
            cached,
            layout,
            why_it_matters=why or None,
            source_url=row["link"],
        )
        article_body += faq_to_html(faq_list, section_class="news-faq")
        hero = (cached[0].get("local_url") if cached else None) or (
            images_meta[0]["url"] if images_meta else row["image_url"]
        )

        words = re.findall(r"[a-z]{4,}", display_h1.lower())
        keywords = ", ".join(
            result.get("keywords")
            or list(dict.fromkeys(words[:6] + ["celebrity news", "entertainment"]))
        )

        conn.execute(
            """
            UPDATE stories SET
                slug = ?,
                title = ?,
                seo_title = ?,
                meta_description = ?,
                keywords = ?,
                article_body = ?,
                images_json = ?,
                image_alt = ?,
                image_url = COALESCE(?, image_url),
                source_title = ?,
                faq_json = ?,
                status = 'published',
                enriched_at = datetime('now'),
                error_message = NULL
            WHERE id = ?
            """,
            (
                slug,
                display_h1,
                seo_title,
                meta_description,
                keywords,
                article_body,
                json.dumps(cached),
                tmz_title,
                hero,
                tmz_title,
                json.dumps(faq_list, ensure_ascii=False),
                story_id,
            ),
        )
        conn.commit()
        conn.close()
        return "published"
    except Exception as exc:
        logger.exception("Enrich failed for story %s", story_id)
        conn.execute(
            """
            UPDATE stories SET status = 'failed', error_message = ?, enriched_at = datetime('now')
            WHERE id = ?
            """,
            (str(exc)[:500], story_id),
        )
        conn.commit()
        conn.close()
        return "failed"


def enrich_backlog(
    *,
    first_batch: int | None = None,
    rounds: int | None = None,
    batch: int | None = None,
) -> dict[str, int | list[str]]:
    """Multiple enrich rounds per run so backlog clears without a separate job."""
    rounds_n = max(1, rounds if rounds is not None else SETTINGS.reenrich_rounds)
    follow_batch = batch if batch is not None else SETTINGS.reenrich_batch_size
    totals: dict[str, int | list[str]] = {
        "enriched": 0,
        "failed": 0,
        "attempted": 0,
        "slugs": [],
        "rounds_run": 0,
    }
    slugs: list[str] = []
    for i in range(rounds_n):
        if i == 0 and first_batch is not None:
            limit = first_batch
        else:
            limit = follow_batch
        stats = enrich_pending(limit=limit)
        totals["rounds_run"] = int(totals["rounds_run"]) + 1
        totals["enriched"] = int(totals["enriched"]) + int(stats.get("enriched", 0))
        totals["failed"] = int(totals["failed"]) + int(stats.get("failed", 0))
        totals["attempted"] = int(totals["attempted"]) + int(stats.get("attempted", 0))
        for s in stats.get("slugs") or []:
            if s and s not in slugs:
                slugs.append(str(s))
        if int(stats.get("attempted", 0)) == 0:
            break
    totals["slugs"] = slugs
    return totals


def enrich_pending(limit: int | None = None) -> dict[str, int | list[str]]:
    from app.database import connect as db_connect, get_story_by_id, ids_needing_enrichment, init_db

    batch = limit if limit is not None else SETTINGS.enrich_batch_size
    conn = db_connect()
    init_db(conn)
    story_ids = ids_needing_enrichment(conn, batch)
    conn.close()

    ok = 0
    failed = 0
    slugs: list[str] = []
    for story_id in story_ids:
        outcome = enrich_story_record(story_id)
        if outcome == "published":
            ok += 1
            conn = db_connect()
            row = get_story_by_id(conn, story_id)
            if row and row["slug"]:
                slugs.append(str(row["slug"]))
            conn.close()
        elif outcome == "failed":
            failed += 1
    return {"enriched": ok, "failed": failed, "attempted": len(story_ids), "slugs": slugs}


def mark_stories_for_reenrich(*, all_published: bool = False) -> int:
    conn = connect()
    if all_published:
        cur = conn.execute(
            """
            UPDATE stories SET status = 'pending'
            WHERE status = 'published'
            """
        )
    else:
        cur = conn.execute(
            """
            UPDATE stories SET status = 'pending'
            WHERE status = 'published'
              AND (
                seo_title LIKE '%| Detailz'
                OR article_body LIKE '%Here''s the latest:%'
                OR article_body LIKE '%The lead paragraphs quote the outlet headlines%'
                OR title = source_title
                OR seo_title != source_title
              )
            """
        )
    conn.commit()
    n = cur.rowcount
    conn.close()
    return n