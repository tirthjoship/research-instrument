"""Every screen snapshot ever committed, read from git history.

The scheduled screen job prunes snapshots older than 14 days from the working
tree, but each one was committed on the day it ran. Git keeps them, and the
commit timestamp is the proof of point in time (ADR-068)."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

MARKET_DIRS: dict[str, str] = {
    "us": "data/sample",
    "ca": "data/sample/ca",
    "in": "data/sample/in",
}
_NAME = re.compile(r"^screen_\d{4}-\d{2}-\d{2}\.json$")


@dataclass(frozen=True)
class HistoricalSnapshot:
    market: str
    path: str
    commit_sha: str
    committed_at: str
    payload: dict[str, Any]


def _git(repo: str, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout


def list_additions(
    repo: str, market: str, ref: str = "HEAD"
) -> list[tuple[str, str, str]]:
    """(path, commit_sha, committed_at) for every snapshot file ever added in
    the market's directory, earliest add per path, sorted by path."""
    folder = MARKET_DIRS[market]
    out = _git(
        repo,
        "log",
        ref,
        "--diff-filter=A",
        "--format=@@%H%x09%cI",
        "--name-only",
        "--",
        folder,
    )
    earliest: dict[str, tuple[str, str]] = {}
    sha = stamp = ""
    for line in out.splitlines():
        if line.startswith("@@"):
            sha, stamp = line[2:].split("\t")
            continue
        if not line.strip():
            continue
        p = PurePosixPath(line)
        if str(p.parent) != folder or not _NAME.match(p.name):
            continue
        earliest[line] = (
            sha,
            stamp,
        )  # log is newest first: last write is the earliest add
    return sorted((p, s, t) for p, (s, t) in earliest.items())


def load_history(repo: str, market: str, ref: str = "HEAD") -> list[HistoricalSnapshot]:
    snaps: list[HistoricalSnapshot] = []
    for path, sha, stamp in list_additions(repo, market, ref):
        payload = json.loads(_git(repo, "show", f"{sha}:{path}"))
        snaps.append(HistoricalSnapshot(market, path, sha, stamp, payload))
    return snaps
