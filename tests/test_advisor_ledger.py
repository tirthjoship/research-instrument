"""AdvisorLedger: append/dedupe, open items, blocking, decisions, guarded push."""

from __future__ import annotations

import subprocess
from datetime import date
from pathlib import Path

import pytest

from application.advisor_ledger import ADVISOR_FILES, AdvisorLedger

GIT = [
    "git",
    "-c",
    "user.name=test",
    "-c",
    "user.email=test@example.com",
    "-c",
    "commit.gpgsign=false",
]


def _advice(key: str, kind: str, ticker: str, as_of: str) -> dict[str, object]:
    return {
        "key": key,
        "kind": kind,
        "ticker": ticker,
        "as_of": as_of,
        "rules_version": "advisor-v1",
    }


def _run(cwd: Path, *args: str) -> str:
    return subprocess.run(
        [*GIT, *args], cwd=cwd, capture_output=True, text=True, check=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, Path]:
    bare = tmp_path / "remote.git"
    subprocess.run(
        ["git", "init", "--bare", "-b", "main", str(bare)],
        check=True,
        capture_output=True,
    )
    clone = tmp_path / "ledger"
    subprocess.run(
        ["git", "clone", str(bare), str(clone)], check=True, capture_output=True
    )
    _run(clone, "checkout", "-B", "main")
    return bare, clone


def test_append_and_dedupe(tmp_path: Path) -> None:
    led = AdvisorLedger(str(tmp_path))
    row = _advice("k1", "trim", "AAA", "2026-12-13")
    assert led.append("advice", [row, row]) == 1
    assert led.append("advice", [row]) == 0
    assert led.read("advice") == [row]


def test_rejects_unknown_file(tmp_path: Path) -> None:
    led = AdvisorLedger(str(tmp_path))
    with pytest.raises(ValueError):
        led.append("holdings", [{"key": "x"}])
    with pytest.raises(ValueError):
        led.read("holdings")


def test_open_items_closed_by_decision_and_closure(tmp_path: Path) -> None:
    led = AdvisorLedger(str(tmp_path))
    led.append(
        "advice",
        [
            _advice("a", "trim", "AAA", "2026-12-13"),
            _advice("b", "route", "VOO", "2026-12-13"),
            _advice("c", "glide", "BBB", "2026-12-13"),
            _advice("d", "warning", "CCC", "2026-12-13"),
        ],
    )
    assert {r["key"] for r in led.open_items()} == {"a", "b", "c"}
    led.record_decision("a", "accepted", 1.0, "", date(2026, 12, 14))
    led.append(
        "closures", [{"key": "b|closure", "advice_key": "b", "date": "2026-12-20"}]
    )
    assert [r["key"] for r in led.open_items()] == ["c"]


def test_blocked_tickers_month_logic(tmp_path: Path) -> None:
    led = AdvisorLedger(str(tmp_path))
    led.append(
        "advice",
        [
            _advice("a", "trim", "AAA", "2026-11-10"),
            _advice("b", "trim", "BBB", "2026-12-01"),
            _advice("c", "route", "CCC", "2026-10-01"),
        ],
    )
    led.record_decision("a", "declined", None, "no", date(2026, 11, 11))
    led.record_decision("b", "accepted", 2.0, "", date(2026, 12, 2))
    # AAA decided in Nov -> blocked only for Nov; BBB blocked in Dec; CCC open -> always.
    assert led.blocked_tickers("2026-11") == frozenset({"AAA", "CCC"})
    assert led.blocked_tickers("2026-12") == frozenset({"BBB", "CCC"})


def test_glide_queued(tmp_path: Path) -> None:
    led = AdvisorLedger(str(tmp_path))
    led.append("advice", [_advice("g", "glide", "AAA", "2026-12-05")])
    assert led.glide_queued("2026-12")
    assert not led.glide_queued("2026-11")


def test_record_decision_row_and_validation(tmp_path: Path) -> None:
    led = AdvisorLedger(str(tmp_path))
    led.append("advice", [_advice("a", "trim", "AAA", "2026-12-13")])
    with pytest.raises(ValueError):
        led.record_decision("nope", "accepted", None, "", date(2026, 12, 14))
    with pytest.raises(ValueError):
        led.record_decision("a", "maybe", None, "", date(2026, 12, 14))
    row = led.record_decision("a", "modified", 3.5, "half", date(2026, 12, 14))
    assert row == {
        "key": "a|decision",
        "advice_key": "a",
        "date": "2026-12-14",
        "action": "modified",
        "shares": 3.5,
        "note": "half",
        "rules_version": "advisor-v1",
    }
    assert led.read("decisions") == [row]
    with pytest.raises(ValueError):
        led.record_decision("a", "accepted", None, "", date(2026, 12, 15))


def test_push_happy_path_lands_commit_on_remote(repo: tuple[Path, Path]) -> None:
    bare, clone = repo
    led = AdvisorLedger(str(clone))
    led.append("advice", [_advice("a", "trim", "AAA", "2026-12-13")])
    _push_with_identity(led, "first")
    assert "first" in _run(bare, "log", "main", "--format=%s")
    # no-op second push must not fail or add a commit
    _push_with_identity(led, "again")
    assert _run(bare, "log", "main", "--format=%s").split() == ["first"]
    led.append("advice", [_advice("b", "trim", "BBB", "2026-12-14")])
    _push_with_identity(led, "second")
    assert _run(bare, "log", "main", "--format=%s").split() == ["second", "first"]


def test_push_refuses_rewritten_line(repo: tuple[Path, Path]) -> None:
    _, clone = repo
    led = AdvisorLedger(str(clone))
    led.append("advice", [_advice("a", "trim", "AAA", "2026-12-13")])
    _push_with_identity(led, "first")
    p = clone / "advice.jsonl"
    p.write_text(p.read_text().replace("AAA", "ZZZ"))
    with pytest.raises(RuntimeError, match="advice"):
        _push_with_identity(led, "tamper")


def _push_with_identity(led: AdvisorLedger, msg: str) -> None:
    import os

    env = {
        "GIT_AUTHOR_NAME": "test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "commit.gpgsign",
        "GIT_CONFIG_VALUE_0": "false",
    }
    old = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        led.push(msg)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_files_constant() -> None:
    assert "advice" in ADVISOR_FILES and len(ADVISOR_FILES) == 7


def test_effective_targets_latest_review_else_defaults(tmp_path: Path) -> None:
    from domain.advisor import TIER_TARGETS, Tier

    led = AdvisorLedger(str(tmp_path))
    assert led.effective_targets() == TIER_TARGETS
    led.append(
        "tier_reviews",
        [
            {
                "key": "2027Q2",
                "targets": {"core": 0.5, "dynamic": 0.3, "moonshot": 0.2},
            },
            {
                "key": "2027Q1",
                "targets": {"core": 0.4, "dynamic": 0.4, "moonshot": 0.2},
            },
        ],
    )
    assert led.effective_targets() == {
        Tier.CORE: 0.5,
        Tier.DYNAMIC: 0.3,
        Tier.MOONSHOT: 0.2,
    }
