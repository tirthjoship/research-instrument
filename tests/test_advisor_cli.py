"""Advisor CLI: advise, advise-decide, advise-review, advise-score (fakes only)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from application import advisor_review as _rev
from application.advise_use_case import AdviceReport
from application.advisor_ledger import AdvisorLedger
from application.cli import advisor_commands as ac
from application.cli import cli
from domain.advisor import AdviceItem, Tier


def _item(kind: str, key: str, ticker: str | None = "AAA") -> AdviceItem:
    return AdviceItem(
        key=key,
        as_of="2026-12-13",
        kind=kind,
        ticker=ticker,
        sector="Tech",
        account_type="RRSP",
        currency="USD",
        shares=12.5,
        amount_cad=1234.5,
        reason="over limit",
        explainer="concentration",
        warnings=("w1",),
        rules_version="advisor-v1",
    )


def _report(stale: bool) -> AdviceReport:
    items = (
        ()
        if stale
        else (
            _item("trim", "k-trim"),
            _item("stop_adding", "k-stop"),
            _item("route", "k-route", "VOO"),
            _item("glide", "k-glide"),
            _item("review", "k-review"),
        )
    )
    return AdviceReport(
        as_of="2026-12-13",
        holdings_date="2026-11-01" if stale else "2026-12-10",
        stale=stale,
        items=items,
        ticker_weights={"AAA": 0.25},
        sector_weights={"Tech": 0.4},
        tier_weights={Tier.CORE: 0.3, Tier.DYNAMIC: 0.5, Tier.MOONSHOT: 0.2},
        warnings=("stale_holdings",) if stale else (),
    )


class _FakeUC:
    def __init__(self, report: AdviceReport) -> None:
        self.report = report
        self.kwargs: dict[str, object] = {}

    def run(self, **kwargs: object) -> AdviceReport:
        self.kwargs = kwargs
        return self.report


@pytest.fixture
def ledger_dir(tmp_path: Path) -> Path:
    d = tmp_path / "ledger"
    d.mkdir()
    return d


@pytest.fixture
def holdings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    p = tmp_path / "h.csv"
    p.write_text("x")
    monkeypatch.setattr(ac, "read_holdings", lambda path: ["H"])
    monkeypatch.setattr(ac, "load_cash", lambda path: [])
    monkeypatch.setattr(ac, "load_tier_overrides", lambda path: {})
    return p


def _advise(args: list[str]) -> object:
    return CliRunner().invoke(cli, ["advise", *args])


def test_advise_prints_sections(
    monkeypatch: pytest.MonkeyPatch, ledger_dir: Path, holdings: Path
) -> None:
    uc = _FakeUC(_report(False))
    monkeypatch.setattr(ac, "_advise_use_case", lambda ledger: uc)
    res = _advise(
        [
            "--holdings",
            str(holdings),
            "--ledger",
            str(ledger_dir),
            "--as-of",
            "2026-12-13",
        ]
    )
    assert res.exit_code == 0, res.output  # type: ignore[attr-defined]
    out = res.output  # type: ignore[attr-defined]
    for head in (
        "Trims",
        "Stop adding",
        "Route proceeds",
        "Glide-path review",
        "Review alerts",
    ):
        assert head in out
    assert "Single-stock concentration" in out
    assert "1,234.50" in out and "12.5" in out
    assert "STALE" not in out
    assert "Tier weights" in out
    assert uc.kwargs["fractional"] is True


def test_advise_stale_banner_and_whole_shares(
    monkeypatch: pytest.MonkeyPatch, ledger_dir: Path, holdings: Path
) -> None:
    uc = _FakeUC(_report(True))
    monkeypatch.setattr(ac, "_advise_use_case", lambda ledger: uc)
    res = _advise(
        [
            "--holdings",
            str(holdings),
            "--ledger",
            str(ledger_dir),
            "--whole-shares",
            "--push",
        ]
    )
    assert res.exit_code == 0, res.output  # type: ignore[attr-defined]
    assert "STALE" in res.output  # type: ignore[attr-defined]
    assert uc.kwargs["fractional"] is False


def test_advise_push_after_fresh_run(
    monkeypatch: pytest.MonkeyPatch, ledger_dir: Path, holdings: Path
) -> None:
    pushed: list[str] = []
    monkeypatch.setattr(AdvisorLedger, "push", lambda self, m: pushed.append(m))
    monkeypatch.setattr(ac, "_advise_use_case", lambda ledger: _FakeUC(_report(False)))
    res = _advise(["--holdings", str(holdings), "--ledger", str(ledger_dir), "--push"])
    assert res.exit_code == 0, res.output  # type: ignore[attr-defined]
    assert pushed == ["advice 2026-12-13"]


def test_stale_run_does_not_push(
    monkeypatch: pytest.MonkeyPatch, ledger_dir: Path, holdings: Path
) -> None:
    pushed: list[str] = []
    monkeypatch.setattr(AdvisorLedger, "push", lambda self, m: pushed.append(m))
    monkeypatch.setattr(ac, "_advise_use_case", lambda ledger: _FakeUC(_report(True)))
    res = _advise(["--holdings", str(holdings), "--ledger", str(ledger_dir), "--push"])
    assert res.exit_code == 0, res.output  # type: ignore[attr-defined]
    assert pushed == []


def test_missing_ledger_exits_nonzero_and_not_created(tmp_path: Path) -> None:
    missing = tmp_path / "nope"
    res = CliRunner().invoke(cli, ["advise-score", "--ledger", str(missing)])
    assert res.exit_code != 0
    assert "ledger" in res.output.lower()
    assert not missing.exists()


def test_ledger_env_default(monkeypatch: pytest.MonkeyPatch, ledger_dir: Path) -> None:
    monkeypatch.setenv("RI_PRIVATE_LEDGER", str(ledger_dir))
    monkeypatch.setattr(ac, "_price_provider", lambda: (lambda t: []))
    res = CliRunner().invoke(cli, ["advise-score"])
    assert res.exit_code == 0, res.output


def test_decide_unknown_key_rejected(ledger_dir: Path) -> None:
    res = CliRunner().invoke(
        cli, ["advise-decide", "nope", "accepted", "--ledger", str(ledger_dir)]
    )
    assert res.exit_code != 0
    assert "unknown advice key" in res.output


def test_decide_records_then_rejects_duplicate(ledger_dir: Path) -> None:
    AdvisorLedger(str(ledger_dir)).append(
        "advice",
        [
            {
                "key": "k1",
                "kind": "trim",
                "ticker": "AAA",
                "as_of": "2026-12-13",
                "rules_version": "advisor-v1",
            }
        ],
    )
    args = [
        "advise-decide",
        "k1",
        "modified",
        "--shares",
        "3",
        "--note",
        "half",
        "--ledger",
        str(ledger_dir),
    ]
    first = CliRunner().invoke(cli, args)
    assert first.exit_code == 0, first.output
    rows = [
        json.loads(x) for x in (ledger_dir / "decisions.jsonl").read_text().splitlines()
    ]
    assert rows[0]["action"] == "modified" and rows[0]["shares"] == 3.0
    second = CliRunner().invoke(cli, args)
    assert second.exit_code != 0
    assert "already decided" in second.output


def test_review_calls_through(
    monkeypatch: pytest.MonkeyPatch, ledger_dir: Path
) -> None:
    seen: dict[str, object] = {}

    def fake(ledger: object, prices: object, quarter: str) -> dict[str, float]:
        seen["q"] = quarter
        return {"core": 0.4, "dynamic": 0.4, "moonshot": 0.2}

    monkeypatch.setattr(ac, "run_quarterly_review", fake)
    monkeypatch.setattr(ac, "_price_provider", lambda: (lambda t: []))
    res = CliRunner().invoke(
        cli, ["advise-review", "2026Q3", "--ledger", str(ledger_dir)]
    )
    assert res.exit_code == 0, res.output
    assert seen["q"] == "2026Q3"
    assert "core" in res.output and "0.40" in res.output


def test_review_error_is_clean(
    monkeypatch: pytest.MonkeyPatch, ledger_dir: Path
) -> None:
    monkeypatch.setattr(ac, "_price_provider", lambda: (lambda t: []))
    res = CliRunner().invoke(
        cli, ["advise-review", "2099Q1", "--ledger", str(ledger_dir)]
    )
    assert res.exit_code != 0
    assert "not ended" in res.output


def test_score_calls_through(monkeypatch: pytest.MonkeyPatch, ledger_dir: Path) -> None:
    monkeypatch.setattr(
        ac,
        "score_decisions_report",
        lambda ledger, prices, today: _rev.ScoreReport(
            written=2, skipped=1, pending_missing_data=3
        ),
    )
    monkeypatch.setattr(ac, "_price_provider", lambda: (lambda t: []))
    res = CliRunner().invoke(cli, ["advise-score", "--ledger", str(ledger_dir)])
    assert res.exit_code == 0, res.output
    assert (
        "Scored 2 rows; 1 skipped (out of scope); 3 pending (missing data)"
        in res.output
    )


def test_advise_tier_table_shows_effective_targets(
    monkeypatch: pytest.MonkeyPatch, ledger_dir: Path, holdings: Path
) -> None:
    import dataclasses

    rep = dataclasses.replace(
        _report(False),
        targets={Tier.CORE: 0.4, Tier.DYNAMIC: 0.4, Tier.MOONSHOT: 0.2},
    )
    monkeypatch.setattr(ac, "_advise_use_case", lambda ledger: _FakeUC(rep))
    res = _advise(["--holdings", str(holdings), "--ledger", str(ledger_dir)])
    assert res.exit_code == 0, res.output  # type: ignore[attr-defined]
    out = res.output  # type: ignore[attr-defined]
    assert "core       30.0%  target 40%" in out
    assert "dynamic    50.0%  target 40%" in out


def test_advise_prints_open_items(
    monkeypatch: pytest.MonkeyPatch, ledger_dir: Path, holdings: Path
) -> None:
    import dataclasses

    from application.advise_use_case import OpenItem

    rep = dataclasses.replace(
        _report(False),
        open_items=(
            OpenItem("2026-12-06|trim|AAA|RRSP", "trim", "AAA", "RRSP", "2026-12-06"),
        ),
    )
    monkeypatch.setattr(ac, "_advise_use_case", lambda ledger: _FakeUC(rep))
    res = _advise(["--holdings", str(holdings), "--ledger", str(ledger_dir)])
    assert res.exit_code == 0, res.output  # type: ignore[attr-defined]
    out = res.output  # type: ignore[attr-defined]
    assert "Open items" in out
    line = next(ln for ln in out.splitlines() if "2026-12-06|trim|AAA|RRSP" in ln)
    for part in ("trim", "AAA", "RRSP", "issued 2026-12-06"):
        assert part in line


def test_advise_bad_as_of_is_clean_error(
    monkeypatch: pytest.MonkeyPatch, ledger_dir: Path, holdings: Path
) -> None:
    monkeypatch.setattr(ac, "_advise_use_case", lambda ledger: _FakeUC(_report(False)))
    res = _advise(
        ["--holdings", str(holdings), "--ledger", str(ledger_dir), "--as-of", "12/13"]
    )
    assert res.exit_code == 1, res.output  # type: ignore[attr-defined]
    assert "Error:" in res.output and "--as-of" in res.output  # type: ignore[attr-defined]
    assert res.exception is None or isinstance(res.exception, SystemExit)  # type: ignore[attr-defined]


def test_advise_bad_tiers_file_is_clean_error(
    monkeypatch: pytest.MonkeyPatch, ledger_dir: Path, holdings: Path, tmp_path: Path
) -> None:
    from application.advisor_inputs import load_tier_overrides

    tiers = tmp_path / "tiers.yml"
    tiers.write_text("AAA: rocket\n")
    monkeypatch.setattr(ac, "load_tier_overrides", load_tier_overrides)
    monkeypatch.setattr(ac, "_advise_use_case", lambda ledger: _FakeUC(_report(False)))
    res = _advise(
        [
            "--holdings",
            str(holdings),
            "--ledger",
            str(ledger_dir),
            "--tiers",
            str(tiers),
        ]
    )
    assert res.exit_code == 1, res.output  # type: ignore[attr-defined]
    assert "unknown tier" in res.output  # type: ignore[attr-defined]


def test_void_records_reason_and_requires_one(ledger_dir: Path) -> None:
    led = AdvisorLedger(str(ledger_dir))
    led.append(
        "advice",
        [
            {
                "key": "k1",
                "kind": "trim",
                "ticker": "AAA",
                "as_of": "2026-12-13",
                "rules_version": "advisor-v1",
            }
        ],
    )
    missing = CliRunner().invoke(
        cli, ["advise-void", "k1", "--ledger", str(ledger_dir)]
    )
    assert missing.exit_code != 0 and "--reason" in missing.output
    res = CliRunner().invoke(
        cli, ["advise-void", "k1", "--reason", "bug", "--ledger", str(ledger_dir)]
    )
    assert res.exit_code == 0, res.output
    assert res.output.strip() == "Voided k1"
    assert led.voided_keys() == {"k1"}
    again = CliRunner().invoke(
        cli, ["advise-void", "k1", "--reason", "bug", "--ledger", str(ledger_dir)]
    )
    assert again.exit_code != 0 and "already decided or closed" in again.output


def test_void_trim_reports_cascaded_route(ledger_dir: Path) -> None:
    AdvisorLedger(str(ledger_dir)).append(
        "advice",
        [
            {
                "key": "d|trim|A|T",
                "kind": "trim",
                "ticker": "A",
                "as_of": "2026-12-13",
                "rules_version": "advisor-v1",
            },
            {
                "key": "d|route|d|trim|A|T",
                "kind": "route",
                "ticker": "VOO",
                "as_of": "2026-12-13",
                "rules_version": "advisor-v1",
            },
        ],
    )
    res = CliRunner().invoke(
        cli,
        ["advise-void", "d|trim|A|T", "--reason", "bug", "--ledger", str(ledger_dir)],
    )
    assert res.exit_code == 0, res.output
    assert res.output.splitlines() == ["Voided d|trim|A|T", "Voided d|route|d|trim|A|T"]
