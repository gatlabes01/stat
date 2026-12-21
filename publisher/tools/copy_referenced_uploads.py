"""Copy wp-content/uploads files referenced in static HTML into the Pages deploy dir."""

from __future__ import annotations

import re
import sys
from pathlib import Path

SCAN_GLOBS = (
    "index.html",
    "category/**/*.html",
    "news/index.html",
    "trending/index.html",
    "gta6/**/*.html",
)
UPLOAD_RE = re.compile(r"/wp-content/uploads/[^\s\"'>)]+")


def collect_upload_paths(repo: Path) -> set[str]:
    paths: set[str] = set()
    for pattern in SCAN_GLOBS:
        for html in repo.glob(pattern):
            if not html.is_file():
                continue
            text = html.read_text(encoding="utf-8", errors="ignore")
            for m in UPLOAD_RE.findall(text):
                paths.add(m.lstrip("/"))
    return paths


def copy_referenced(repo: Path, dest: Path) -> dict[str, int]:
    copied = missing = 0
    for rel in sorted(collect_upload_paths(repo)):
        if "*" in rel or "?" in rel:
            continue
        src = repo / rel
        if not src.is_file():
            missing += 1
            continue
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        if not out.is_file() or out.stat().st_mtime < src.stat().st_mtime:
            out.write_bytes(src.read_bytes())
        copied += 1
    return {"copied": copied, "missing": missing, "unique": copied + missing}


def main() -> int:
    repo = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    dest = Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/detailz-pages").resolve()
    stats = copy_referenced(repo, dest)
    print(stats, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())