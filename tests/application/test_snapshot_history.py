import json
import subprocess
from pathlib import Path

from application.snapshot_history import list_additions, load_history
from application.track_record_store import committed_text


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def _write(repo: Path, rel: str, as_of: str) -> None:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"as_of": as_of, "candidates": []}))


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    _write(repo, "data/sample/screen_2026-08-03.json", "2026-08-03")
    _write(repo, "data/sample/ca/screen_2026-08-03.json", "2026-08-03")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "one")
    _git(repo, "rm", "-q", "data/sample/screen_2026-08-03.json")
    _write(repo, "data/sample/screen_2026-08-04.json", "2026-08-04")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "two")
    return repo


def test_list_additions_survives_pruning_and_ignores_subdirs(tmp_path) -> None:  # type: ignore[no-untyped-def]
    repo = _repo(tmp_path)
    paths = [p for p, _, _ in list_additions(str(repo), "us")]
    assert paths == [
        "data/sample/screen_2026-08-03.json",
        "data/sample/screen_2026-08-04.json",
    ]
    assert [p for p, _, _ in list_additions(str(repo), "ca")] == [
        "data/sample/ca/screen_2026-08-03.json"
    ]


def test_load_history_reads_payload_at_its_commit(tmp_path) -> None:  # type: ignore[no-untyped-def]
    snaps = load_history(str(_repo(tmp_path)), "us")
    assert [s.payload["as_of"] for s in snaps] == ["2026-08-03", "2026-08-04"]
    assert all(len(s.commit_sha) == 40 for s in snaps)
    assert snaps[0].committed_at[:2] == "20"


def test_committed_text_missing_is_empty(tmp_path) -> None:  # type: ignore[no-untyped-def]
    repo = _repo(tmp_path)
    assert committed_text(str(repo), "HEAD", "data/track_record/monthly.jsonl") == ""
    assert "2026-08-04" in committed_text(
        str(repo), "HEAD", "data/sample/screen_2026-08-04.json"
    )
