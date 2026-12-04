"""Unpushed-work reminder: how far local `main` is ahead of GitHub (no network calls).

Compares against the last-fetched `origin/main`, so it works offline. Returns None when the
repo, git, or the remote branch isn't available.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from fin.config import REPO_ROOT


@dataclass
class Unpushed:
    branch: str
    remote: str
    commits: int
    oldest: datetime | None  # commit time of the oldest unpushed commit

    def days_waiting(self, now: datetime) -> int:
        return (now - self.oldest).days if self.oldest else 0

    def message(self, now: datetime) -> str:
        days = self.days_waiting(now)
        waiting = "today" if days == 0 else f"{days} day{'s' if days != 1 else ''}"
        return (
            f"{self.commits} commit(s) on {self.branch} not pushed to GitHub (oldest: {waiting})."
            f" Push with: git push {self.remote.split('/')[0]} {self.branch}"
        )


def _git(repo: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(
            ["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def unpushed(
    repo: Path = REPO_ROOT, branch: str = "main", remote: str = "origin/main"
) -> Unpushed | None:
    if _git(repo, "rev-parse", "--verify", "-q", remote) is None:
        return None
    count = _git(repo, "rev-list", "--count", f"{remote}..{branch}")
    if count is None:
        return None
    oldest = None
    if int(count):
        stamps = _git(repo, "log", "--format=%ct", f"{remote}..{branch}")
        if stamps:
            oldest = datetime.fromtimestamp(int(stamps.splitlines()[-1]), tz=UTC)
    return Unpushed(branch, remote, int(count), oldest)
