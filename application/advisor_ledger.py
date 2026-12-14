"""Private append-only advisor ledger: a thin wrapper over TrackRecordStore."""

from __future__ import annotations

import os
import subprocess
from datetime import date
from typing import Any

from application.track_record_store import (
    TrackRecordStore,
    committed_text,
    verify_append_only,
)
from domain.advisor import RULES_VERSION, TIER_TARGETS, Tier

ADVISOR_FILES: tuple[str, ...] = (
    "advice",
    "closures",
    "decisions",
    "decision_scores",
    "book_snapshots",
    "tier_membership",
    "tier_reviews",
)
DEFAULT_LEDGER = "../research-instrument-ledger"
_ACTIONABLE = ("trim", "route", "glide")
_ACTIONS = ("accepted", "modified", "declined")
_SOLD = ("accepted", "modified")
_ROUTE_MARK = "|route|"


def route_subject(key: str) -> str | None:
    """Source subject of a route key (`{as_of}|route|{subject}`), else None."""
    _, sep, subject = key.partition(_ROUTE_MARK)
    return subject if sep else None


def resolve_ledger_root() -> str:
    """Private ledger root: env RI_PRIVATE_LEDGER, else the sibling-repo default."""
    return os.environ.get("RI_PRIVATE_LEDGER", DEFAULT_LEDGER)


def _closed(
    decisions: list[dict[str, Any]], closures: list[dict[str, Any]]
) -> set[str]:
    keys = {str(r["advice_key"]) for r in decisions}
    keys |= {str(r["advice_key"]) for r in closures}
    return keys


def open_advice(
    advice: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    closures: list[dict[str, Any]],
    month: str | None = None,
) -> list[dict[str, Any]]:
    """Actionable advice rows with no decision or closure (see AdvisorLedger.open_items)."""
    closed = _closed(decisions, closures)
    out: list[dict[str, Any]] = []
    for r in advice:
        if r.get("kind") not in _ACTIONABLE or str(r["key"]) in closed:
            continue
        if (
            month is not None
            and r.get("kind") == "glide"
            and str(r.get("as_of", ""))[:7] < month
        ):
            continue
        out.append(r)
    return out


class AdvisorLedger:
    def __init__(self, root: str) -> None:
        self._root = root
        self._store = TrackRecordStore(root)

    def read(self, name: str) -> list[dict[str, Any]]:
        self._check(name)
        return self._store.read(name)

    def append(self, name: str, rows: list[dict[str, Any]]) -> int:
        self._check(name)
        return self._store.append_new(name, rows)

    @staticmethod
    def _check(name: str) -> None:
        if name not in ADVISOR_FILES:
            raise ValueError(f"unknown ledger file: {name}")

    def _closed_keys(self) -> set[str]:
        return _closed(self._store.read("decisions"), self._store.read("closures"))

    def open_items(self, month: str | None = None) -> list[dict[str, Any]]:
        """Actionable items with no decision or closure.

        With `month` (YYYY-MM), glide items issued before that month have
        expired and are left out.
        """
        return open_advice(
            self._store.read("advice"),
            self._store.read("decisions"),
            self._store.read("closures"),
            month,
        )

    def _trims_open_or_this_month(self, month: str) -> list[dict[str, Any]]:
        """Trim rows still open, plus trims issued this month; voided ones never count."""
        voided = self.voided_keys()
        open_keys = {
            str(r["key"]) for r in self.open_items() if r.get("kind") == "trim"
        }
        return [
            r
            for r in self._store.read("advice")
            if r.get("kind") == "trim"
            and str(r["key"]) not in voided
            and (
                str(r["key"]) in open_keys or str(r.get("as_of", "")).startswith(month)
            )
        ]

    def blocked_tickers(self, month: str) -> frozenset[str]:
        """Tickers concentration advice must skip: open trims, plus trims issued this month."""
        return frozenset(
            str(r["ticker"])
            for r in self._trims_open_or_this_month(month)
            if r.get("ticker")
        )

    def blocked_sectors(self, month: str) -> frozenset[str]:
        """Sectors with a sector trim still open or issued this month: one third of
        the excess per month, so no second sector trim until next month."""
        return frozenset(
            str(r["sector"])
            for r in self._trims_open_or_this_month(month)
            if r.get("sector")
        )

    def voided_keys(self) -> set[str]:
        """Advice keys closed as void (issued in error): never acted on or scored."""
        return {
            str(r["advice_key"])
            for r in self._store.read("closures")
            if r.get("reason") == "void"
        }

    def void(self, advice_key: str, note: str, on: date) -> list[dict[str, Any]]:
        """Close an advice row issued in error. The row stays in the ledger (it is
        append-only); the void closure removes it from open items, blocking and
        scoring. `note` says why and is required. Voiding a trim also voids its
        open route, whose proceeds will never arrive. Returns the closure rows."""
        if not note.strip():
            raise ValueError("a void needs a reason (note)")
        if advice_key not in {str(r["key"]) for r in self._store.read("advice")}:
            raise ValueError(f"unknown advice key: {advice_key}")
        if advice_key in self._closed_keys():
            raise ValueError(f"advice already decided or closed: {advice_key}")
        keys = [advice_key] + [
            str(r["key"])
            for r in self.open_items()
            if r.get("kind") == "route" and route_subject(str(r["key"])) == advice_key
        ]
        rows: list[dict[str, Any]] = [
            {
                "key": f"{k}|void",
                "advice_key": k,
                "as_of": on.isoformat(),
                "reason": "void",
                "note": (
                    note.strip()
                    if k == advice_key
                    else f"source voided: {note.strip()}"
                ),
                "rules_version": RULES_VERSION,
            }
            for k in keys
        ]
        self._store.append_new("closures", rows)
        return rows

    def review_blocked(self, month: str) -> frozenset[str]:
        """Tickers review alerts and the glide queue skip: blocked_tickers plus
        tickers of glide items still open in this month."""
        glides = {
            str(r["ticker"])
            for r in self.open_items(month)
            if r.get("kind") == "glide" and r.get("ticker")
        }
        return self.blocked_tickers(month) | glides

    def pending_trims(self) -> dict[str, float]:
        """CAD amount of open (not yet decided or seen in holdings) trims per ticker."""
        out: dict[str, float] = {}
        for r in self.open_items():
            if r.get("kind") == "trim" and r.get("ticker"):
                t = str(r["ticker"])
                out[t] = out.get(t, 0.0) + float(r.get("amount_cad") or 0.0)
        return out

    def glide_queued(self, month: str) -> bool:
        voided = self.voided_keys()
        return any(
            r.get("kind") == "glide"
            and str(r.get("as_of", "")).startswith(month)
            and str(r["key"]) not in voided
            for r in self._store.read("advice")
        )

    def effective_targets(self, as_of: date) -> dict[Tier, float]:
        """Targets of the latest tier review written on or before as_of, else TIER_TARGETS."""
        reviews = [
            r
            for r in self._store.read("tier_reviews")
            if date.fromisoformat(str(r["as_of"])) <= as_of
        ]
        if not reviews:
            return dict(TIER_TARGETS)
        latest = max(reviews, key=lambda r: str(r["key"]))
        return {Tier(k): float(v) for k, v in dict(latest["targets"]).items()}

    def routed_subjects(self, open_only: bool = False) -> set[str]:
        """Subjects of route items ever written (or only those still open)."""
        rows = self.open_items() if open_only else self._store.read("advice")
        voided = self.voided_keys()
        out: set[str] = set()
        for r in rows:
            if r.get("kind") != "route" or str(r["key"]) in voided:
                continue
            subject = route_subject(str(r["key"]))
            if subject is not None:
                out.add(subject)
        return out

    def sold_glide_decisions(
        self, as_of: date
    ) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """(glide advice row, decision row) for glide items the owner sold on or before as_of."""
        glides = {
            str(r["key"]): r
            for r in self._store.read("advice")
            if r.get("kind") == "glide"
        }
        return [
            (glides[str(d["advice_key"])], d)
            for d in self._store.read("decisions")
            if str(d["advice_key"]) in glides
            and d.get("action") in _SOLD
            and date.fromisoformat(str(d["date"])) <= as_of
        ]

    def record_decision(
        self, advice_key: str, action: str, shares: float | None, note: str, on: date
    ) -> dict[str, Any]:
        if action not in _ACTIONS:
            raise ValueError(f"action must be one of {_ACTIONS}, got {action!r}")
        if advice_key not in {str(r["key"]) for r in self._store.read("advice")}:
            raise ValueError(f"unknown advice key: {advice_key}")
        if advice_key in self._closed_keys():
            raise ValueError(f"advice already decided or closed: {advice_key}")
        row: dict[str, Any] = {
            "key": f"{advice_key}|decision",
            "advice_key": advice_key,
            "date": on.isoformat(),
            "action": action,
            "shares": shares,
            "note": note,
            "rules_version": RULES_VERSION,
        }
        self._store.append_new("decisions", [row])
        return row

    def _git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args], cwd=self._root, capture_output=True, text=True, check=True
        )

    def push(self, message: str) -> None:
        for name in ADVISOR_FILES:
            path = self._store.path(name)
            current = path.read_text() if path.exists() else ""
            old = committed_text(self._root, "HEAD", f"{name}.jsonl")
            if not verify_append_only(old, current):
                raise RuntimeError(
                    f"{name}.jsonl was rewritten, not appended; refusing to push"
                )
        existing = [f"{n}.jsonl" for n in ADVISOR_FILES if self._store.path(n).exists()]
        if existing:
            # Status and commit are limited to the ledger files, so anything
            # else staged in the ledger repo is never swept into the commit.
            self._git("add", "--", *existing)
            if self._git("status", "--porcelain", "--", *existing).stdout.strip():
                self._git("commit", "-m", message, "--", *existing)
        self._git("push")
