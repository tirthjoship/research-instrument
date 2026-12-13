"""Append-only JSONL store for the track record (ADR-068).

Rows are only ever appended. A row whose "key" already exists is skipped, so the
first computed value always stands. verify_append_only is what CI runs before it
pushes, so an edited line fails the job."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

FILES: tuple[str, ...] = ("snapshots", "pick_outcomes", "monthly")


class TrackRecordStore:
    def __init__(self, root: str) -> None:
        self._root = Path(root)

    def path(self, name: str) -> Path:
        return self._root / f"{name}.jsonl"

    def read(self, name: str) -> list[dict[str, Any]]:
        p = self.path(name)
        if not p.exists():
            return []
        return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]

    def append_new(self, name: str, rows: list[dict[str, Any]]) -> int:
        seen = {str(r["key"]) for r in self.read(name)}
        new: list[dict[str, Any]] = []
        for r in rows:
            k = str(r["key"])
            if k in seen:
                continue
            seen.add(k)
            new.append(r)
        if not new:
            return 0
        self._root.mkdir(parents=True, exist_ok=True)
        with self.path(name).open("a") as fh:
            for r in new:
                fh.write(json.dumps(r, sort_keys=True) + "\n")
        return len(new)


def verify_append_only(old_text: str, new_text: str) -> bool:
    return new_text.startswith(old_text)


def committed_text(repo: str, ref: str, path: str) -> str:
    proc = subprocess.run(
        ["git", "show", f"{ref}:{path}"], cwd=repo, capture_output=True, text=True
    )
    return proc.stdout if proc.returncode == 0 else ""
