"""AdvisorLedger: append/dedupe, open items, blocking, decisions, guarded push."""

from __future__ import annotations

import subprocess
from datetime import date
from pathlib import Path
from typing import Any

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
    # AAA decided in Nov -> blocked only for Nov; BBB blocked in Dec.
    # An open route item (CCC) never blocks concentration advice.
    assert led.blocked_tickers("2026-11") == frozenset({"AAA"})
    assert led.blocked_tickers("2026-12") == frozenset({"BBB"})


def test_open_trim_blocks_until_decided_glide_never_blocks_trims(
    tmp_path: Path,
) -> None:
    led = AdvisorLedger(str(tmp_path))
    led.append(
        "advice",
        [
            _advice("t", "trim", "AAA", "2026-10-05"),
            _advice("g", "glide", "GGG", "2026-12-03"),
        ],
    )
    assert led.blocked_tickers("2027-01") == frozenset({"AAA"})
    assert "GGG" not in led.blocked_tickers("2026-12")
    # The glide item still holds back review/glide re-advice in its own month.
    assert led.review_blocked("2026-12") == frozenset({"AAA", "GGG"})
    assert led.review_blocked("2027-01") == frozenset({"AAA"})


def test_glide_drops_out_of_open_items_after_its_month(tmp_path: Path) -> None:
    led = AdvisorLedger(str(tmp_path))
    led.append(
        "advice",
        [
            _advice("g", "glide", "GGG", "2026-11-20"),
            _advice("t", "trim", "AAA", "2026-11-20"),
        ],
    )
    assert {r["key"] for r in led.open_items("2026-11")} == {"g", "t"}
    assert {r["key"] for r in led.open_items("2026-12")} == {"t"}
    assert {r["key"] for r in led.open_items()} == {"g", "t"}


def test_pending_trims_sums_open_trim_amounts(tmp_path: Path) -> None:
    led = AdvisorLedger(str(tmp_path))
    rows = [
        {**_advice("t1", "trim", "AAA", "2026-12-01"), "amount_cad": 100.0},
        {**_advice("t2", "trim", "AAA", "2026-12-01"), "amount_cad": 50.0},
        {**_advice("t3", "trim", "BBB", "2026-12-01"), "amount_cad": 70.0},
        {**_advice("r", "route", "VOO", "2026-12-01"), "amount_cad": 99.0},
    ]
    led.append("advice", rows)
    led.record_decision("t3", "declined", None, "", date(2026, 12, 2))
    assert led.pending_trims() == {"AAA": 150.0}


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
    assert led.effective_targets(date(2027, 6, 1)) == TIER_TARGETS
    led.append(
        "tier_reviews",
        [
            {
                "key": "2027Q2",
                "as_of": "2027-04-01",
                "targets": {"core": 0.5, "dynamic": 0.3, "moonshot": 0.2},
            },
            {
                "key": "2027Q1",
                "as_of": "2027-01-05",
                "targets": {"core": 0.4, "dynamic": 0.4, "moonshot": 0.2},
            },
        ],
    )
    assert led.effective_targets(date(2027, 6, 1)) == {
        Tier.CORE: 0.5,
        Tier.DYNAMIC: 0.3,
        Tier.MOONSHOT: 0.2,
    }


def test_effective_targets_ignores_reviews_after_as_of(tmp_path: Path) -> None:
    from domain.advisor import TIER_TARGETS, Tier

    led = AdvisorLedger(str(tmp_path))
    led.append(
        "tier_reviews",
        [
            {
                "key": "2027Q1",
                "as_of": "2027-04-01",
                "targets": {"core": 0.4, "dynamic": 0.4, "moonshot": 0.2},
            }
        ],
    )
    assert led.effective_targets(date(2027, 3, 20)) == TIER_TARGETS
    assert led.effective_targets(date(2027, 4, 2))[Tier.CORE] == 0.4


def test_sold_glide_decisions_ignore_decisions_after_as_of(tmp_path: Path) -> None:
    led = AdvisorLedger(str(tmp_path))
    led.append("advice", [_advice("g", "glide", "AAA", "2027-03-01")])
    led.record_decision("g", "accepted", 1.0, "", date(2027, 4, 1))
    assert led.sold_glide_decisions(date(2027, 3, 20)) == []
    assert len(led.sold_glide_decisions(date(2027, 4, 1))) == 1


def test_push_commits_only_ledger_files(repo: tuple[Path, Path]) -> None:
    bare, clone = repo
    led = AdvisorLedger(str(clone))
    (clone / "README.md").write_text("ledger\n")
    _run(clone, "add", "README.md")
    _run(clone, "commit", "-m", "init")
    _run(clone, "push", "-u", "origin", "main")
    (clone / "notes.txt").write_text("private scratch\n")
    _run(clone, "add", "notes.txt")
    _push_with_identity(led, "nothing")  # only an unrelated staged file
    assert _run(bare, "log", "main", "--format=%s").split() == ["init"]
    led.append("advice", [_advice("a", "trim", "AAA", "2026-12-13")])
    _push_with_identity(led, "first")
    files = _run(bare, "show", "--name-only", "--format=", "main").split()
    assert files == ["advice.jsonl"]
    assert "notes.txt" in _run(clone, "diff", "--cached", "--name-only")


def test_git_hook_variables_do_not_reach_tests() -> None:
    """The pre-push hook runs the suite with GIT_DIR/GIT_INDEX_FILE set; the
    conftest fixture must remove them so tmp-repo tests can't touch the checkout."""
    import os

    for var in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_COMMON_DIR"):
        assert var not in os.environ


def _sector_trim(key: str, ticker: str, sector: str, as_of: str) -> dict[str, Any]:
    row = _advice(key, "trim", ticker, as_of)
    row["sector"] = sector
    return row


def test_blocked_sectors_this_month_and_open(tmp_path: Path) -> None:
    led = AdvisorLedger(str(tmp_path))
    led.append(
        "advice",
        [
            _sector_trim("s1", "AAA", "Tech", "2026-12-13"),
            _advice("t1", "trim", "BBB", "2026-12-13"),  # stock rule: no sector
            _sector_trim("s2", "CCC", "Energy", "2026-11-02"),
        ],
    )
    led.record_decision("s2", "accepted", 1.0, "", date(2026, 11, 3))
    assert led.blocked_sectors("2026-12") == frozenset({"Tech"})
    # Next month: s1 is still open, so Tech stays blocked until decided.
    assert led.blocked_sectors("2027-01") == frozenset({"Tech"})
    led.record_decision("s1", "accepted", 1.0, "", date(2026, 12, 14))
    assert led.blocked_sectors("2027-01") == frozenset()


def test_void_closes_unblocks_and_refuses_decisions(tmp_path: Path) -> None:
    led = AdvisorLedger(str(tmp_path))
    led.append("advice", [_sector_trim("s1", "AAA", "Tech", "2026-12-13")])
    led.void("s1", "duplicate sector trim from a same-day rerun", date(2026, 12, 13))
    assert led.open_items() == []
    assert "AAA" not in led.blocked_tickers("2026-12")
    assert led.blocked_sectors("2026-12") == frozenset()
    assert led.voided_keys() == {"s1"}
    (row,) = led.read("closures")
    assert row["reason"] == "void"
    assert row["note"] == "duplicate sector trim from a same-day rerun"
    with pytest.raises(ValueError, match="already decided or closed"):
        led.record_decision("s1", "declined", None, "", date(2026, 12, 14))
    with pytest.raises(ValueError, match="already decided or closed"):
        led.void("s1", "again", date(2026, 12, 14))
    with pytest.raises(ValueError, match="unknown advice key"):
        led.void("nope", "x", date(2026, 12, 14))
    with pytest.raises(ValueError, match="reason"):
        led.void("s1", "  ", date(2026, 12, 14))


def test_void_trim_also_voids_its_open_route(tmp_path: Path) -> None:
    led = AdvisorLedger(str(tmp_path))
    trim = _sector_trim("2026-12-13|trim|AAA|TFSA", "AAA", "Tech", "2026-12-13")
    route = _advice(
        "2026-12-13|route|2026-12-13|trim|AAA|TFSA", "route", "VOO", "2026-12-13"
    )
    led.append("advice", [trim, route])
    rows = led.void(trim["key"], "bug", date(2026, 12, 13))
    assert [r["advice_key"] for r in rows] == [trim["key"], route["key"]]
    assert led.voided_keys() == {trim["key"], route["key"]}
    assert led.open_items() == []


def test_voided_glide_and_route_do_not_count(tmp_path: Path) -> None:
    led = AdvisorLedger(str(tmp_path))
    glide = _advice("2026-12-13|glide|AAA|None", "glide", "AAA", "2026-12-13")
    route = _advice("2026-12-13|route|glide:x", "route", "VOO", "2026-12-13")
    led.append("advice", [glide, route])
    assert led.glide_queued("2026-12") and "glide:x" in led.routed_subjects()
    led.void(glide["key"], "bug", date(2026, 12, 13))
    led.void(route["key"], "bug", date(2026, 12, 13))
    assert not led.glide_queued("2026-12")
    assert "glide:x" not in led.routed_subjects()
