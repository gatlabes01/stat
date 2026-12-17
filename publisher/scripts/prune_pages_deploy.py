"""Copy repo to a deploy dir under Cloudflare Pages 20k file limit."""

from __future__ import annotations

import fnmatch
import re
import shutil
import sys
from pathlib import Path


def load_patterns(assetsignore: Path) -> list[str]:
    lines = assetsignore.read_text(encoding="utf-8").splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]


def matches(path: str, patterns: list[str]) -> bool:
    p = path.replace("\\", "/")
    for pat in patterns:
        if pat.endswith("/"):
            base = pat.rstrip("/")
            if p == base or p.startswith(base + "/"):
                return True
        elif "**" in pat:
            rx = "^" + re.escape(pat).replace("\\*\\*", ".*").replace("\\*", "[^/]*") + "$"
            if re.match(rx, p):
                return True
        elif "*" in pat:
            if fnmatch.fnmatch(p, pat) or fnmatch.fnmatch(p.rsplit("/", 1)[-1], pat):
                return True
        elif p == pat or p.startswith(pat + "/"):
            return True
    return False


def prune(src: Path, dest: Path) -> dict[str, int]:
    patterns = load_patterns(src / ".assetsignore")
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    copied = skipped = 0
    for item in src.rglob("*"):
        if not item.is_file():
            continue
        rel = item.relative_to(src).as_posix()
        if matches(rel, patterns):
            skipped += 1
            continue
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, out)
        copied += 1
    return {"copied": copied, "skipped": skipped}


def main() -> int:
    src = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    dest = Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/detailz-pages").resolve()
    stats = prune(src, dest)
    print(stats, flush=True)
    if stats["copied"] > 20000:
        print("ERROR: still over 20000 files", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())