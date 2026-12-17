from __future__ import annotations

import json
import os
from pathlib import Path

from app.config import SETTINGS


def write_publish_pulse(
    *,
    kind: str,
    fresh_slugs: list[str],
    repo_root: Path | None = None,
) -> Path | None:
    slugs = [str(s) for s in fresh_slugs if s]
    if not slugs:
        return None
    root = Path(repo_root or SETTINGS.repo_root).resolve()
    path = root / ".detailz-pulse.json"
    path.write_text(
        json.dumps(
            {"kind": kind, "fresh_slugs": slugs, "repo_root": str(root)},
            indent=0,
        ),
        encoding="utf-8",
    )
    return path


def defer_instant_index() -> bool:
    return os.environ.get("DEFER_INSTANT_INDEX", "").lower() in ("1", "true", "yes")