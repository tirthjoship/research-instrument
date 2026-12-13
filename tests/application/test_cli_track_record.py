import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from click.testing import CliRunner

from application import cli as cli_mod
from application.snapshot_history import HistoricalSnapshot


def _series(n: int = 120) -> list[tuple[datetime, float]]:
    d0 = datetime(2026, 8, 1)
    return [(d0 + timedelta(days=i), 10.0 + i * 0.1) for i in range(n)]


def _hist(as_of: str) -> HistoricalSnapshot:
    payload = {
        "as_of": as_of,
        "regime": "NEUTRAL",
        "abstained": False,
        "candidates": [{"ticker": f"T{i}", "composite": float(i)} for i in range(12)],
    }
    return HistoricalSnapshot("us", "p", "a" * 40, f"{as_of}T22:00:00+00:00", payload)


def test_update_then_summary(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(
        "application.snapshot_history.load_history",
        lambda repo, market, ref="HEAD": (
            [_hist("2026-08-03"), _hist("2026-09-01")] if market == "us" else []
        ),
    )
    monkeypatch.setattr(
        "application.price_returns.load_price_series",
        lambda ticker, start, end, *, strict=False: _series(),
    )
    root = str(tmp_path / "tr")
    res = CliRunner().invoke(
        cli_mod.cli, ["track-record-update", "--root", root, "--market", "us"]
    )
    assert res.exit_code == 0, res.output
    assert "us: +2 snapshots" in res.output
    res = CliRunner().invoke(cli_mod.cli, ["track-record-summary", "--root", root])
    assert res.exit_code == 0, res.output
    assert "us backfill: 1 months" in res.output


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def test_verify_detects_edited_line(tmp_path) -> None:  # type: ignore[no-untyped-def]
    repo = tmp_path / "r"
    (repo / "tr").mkdir(parents=True)
    _git(repo, "init", "-q")
    f = repo / "tr" / "monthly.jsonl"
    f.write_text('{"key": "a"}\n')
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "x")
    run = lambda: CliRunner().invoke(  # noqa: E731
        cli_mod.cli, ["track-record-verify", "--repo", str(repo), "--root", "tr"]
    )
    f.write_text('{"key": "a"}\n{"key": "b"}\n')
    assert run().exit_code == 0
    f.write_text('{"key": "A"}\n{"key": "b"}\n')
    res = run()
    assert res.exit_code != 0
    assert "TAMPER: monthly" in res.output
