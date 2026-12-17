"""Strip git conflict markers; union-merge sitemap XML, else keep newest side (incoming)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

BLOCK = re.compile(
    r"<<<<<<< HEAD\r?\n(.*?)=======\r?\n(.*?)>>>>>>> [^\r\n]+\r?\n",
    re.S,
)


def _dedupe_url_lines(chunk: str) -> str:
    lines = [ln for ln in chunk.splitlines() if "<url>" in ln and "</url>" in ln]
    seen: set[str] = set()
    out: list[str] = []
    for ln in lines:
        m = re.search(r"<loc>\s*([^<\s]+)\s*</loc>", ln)
        if not m:
            continue
        loc = m.group(1)
        if loc in seen:
            continue
        seen.add(loc)
        out.append(ln)
    return "\n".join(out) + ("\n" if out else "")


def resolve_text(text: str, path: Path) -> str:
    if not text or "<<<<<<< HEAD" not in text:
        return text
    is_sitemap = path.suffix == ".xml" and "sitemap" in path.name.lower()

    while "<<<<<<< HEAD" in text:
        m = BLOCK.search(text)
        if not m:
            break
        head, incoming = m.group(1), m.group(2)
        if is_sitemap:
            merged = _dedupe_url_lines(head + "\n" + incoming)
        elif not incoming.strip():
            merged = head
        elif not head.strip():
            merged = incoming
        else:
            merged = incoming
        text = text[: m.start()] + merged + text[m.end() :]
    return text


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    n = 0
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix not in (".html", ".xml", ".json"):
            continue
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if "<<<<<<< HEAD" not in raw:
            continue
        path.write_text(resolve_text(raw, path), encoding="utf-8")
        n += 1
        print(path.relative_to(root))
    print("resolved_files", n)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())