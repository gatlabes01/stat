from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path


def _run(cmd: list[str], cwd: Path, extra_env: dict | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, check=False, env=env)


def _try_resolve_rebase_conflicts(root: Path) -> bool:
    marker = _run(["git", "diff", "--name-only", "--diff-filter=U"], root)
    conflicted = [ln.strip() for ln in marker.stdout.splitlines() if ln.strip()]
    if not conflicted and "<<<<<<< HEAD" not in _run(["git", "status"], root).stdout:
        return False
    tool = root / "publisher" / "tools" / "resolve_merge_markers.py"
    if tool.is_file():
        _run(["python", str(tool), str(root)], root)
    else:
        return False
    _run(["git", "add", "-A"], root)
    cont = _run(
        ["git", "rebase", "--continue"],
        root,
        extra_env={"GIT_EDITOR": "true", "GIT_TERMINAL_PROMPT": "0"},
    )
    return cont.returncode == 0


def push_branch_with_retry(
    root: Path,
    *,
    remote: str,
    branch: str,
    attempts: int = 8,
) -> None:
    last_err = ""
    for attempt in range(attempts):
        fetch = _run(["git", "fetch", remote, branch], root)
        if fetch.returncode != 0:
            last_err = fetch.stderr or fetch.stdout or "git fetch failed"
            time.sleep(2 * (attempt + 1))
            continue
        pull = _run(
            ["git", "pull", "--rebase", "--autostash", remote, branch],
            root,
        )
        if pull.returncode != 0:
            last_err = pull.stderr or pull.stdout or "git pull --rebase failed"
            if not _try_resolve_rebase_conflicts(root):
                _run(["git", "rebase", "--abort"], root)
                time.sleep(2 * (attempt + 1))
                continue
        push = _run(["git", "push", remote, branch], root)
        if push.returncode == 0:
            return
        last_err = push.stderr or push.stdout or "git push failed"
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(last_err)