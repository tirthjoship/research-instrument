"""weekly-review CLI with fakes injected through the module builders."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest
from click.testing import CliRunner

from application.advise_use_case import AdviceReport
from application.advisor_ledger import AdvisorLedger
from application.cli import cli
from application.cli import review_commands as rc
from application.weekly_review_use_case import WeeklyReviewUseCase
from domain.advisor import Tier
from tests.fakes.daily_bars_fake import FakeDailyBars
from tests.fakes.flow_facts_fake import FakeFlowFacts
from tests.test_weekly_review_use_case import _item, _universe

TICKERS = ["AAA", "BBB", "CCC"]


ROOTS: list[str] = []


class _FakeAdvise:
    def run(self, **kwargs: object) -> AdviceReport:
        self.kwargs = kwargs
        return AdviceReport(
            as_of="2026-12-11",
            holdings_date="2026-12-11",
            stale=False,
            items=(_item("trim", "AAA", None),),
            ticker_weights={"AAA": 0.5, "BBB": 0.3, "CCC": 0.2},
            sector_weights={},
            tier_weights={Tier.CORE: 0.3, Tier.DYNAMIC: 0.5, Tier.MOONSHOT: 0.2},
            warnings=(),
        )


def test_weekly_review_writes_json_and_prints_no_amounts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    csv = tmp_path / "h.csv"
    csv.write_text(
        "symbol,quantity,book value (cad),exchange,account type\n"
        "AAA,10,5000,NASDAQ,TFSA\nBBB,5,3000,NASDAQ,TFSA\nCCC,5,2000,NASDAQ,TFSA\n"
    )
    brief = tmp_path / "b.json"
    brief.write_text(json.dumps({"regime": "NEUTRAL", "candidates": []}))
    ROOTS.clear()

    def build(ledger: AdvisorLedger) -> _FakeAdvise:
        ROOTS.append(ledger._root)
        assert Path(ledger._root).is_dir()
        return _FakeAdvise()

    monkeypatch.setattr(rc, "_advise_use_case", build)
    monkeypatch.setattr(
        rc,
        "_review_use_case",
        lambda: WeeklyReviewUseCase(
            FakeDailyBars(_universe(TICKERS)), FakeFlowFacts({})
        ),
    )
    monkeypatch.setattr(
        rc, "_sectors", lambda ts: {t: "Information Technology" for t in ts}
    )
    out = tmp_path / "o" / "weekly_review.json"
    res = CliRunner().invoke(
        cli,
        [
            "weekly-review",
            "--holdings",
            str(csv),
            "--brief-summary",
            str(brief),
            "--out",
            str(out),
            "--as-of",
            "2026-12-11",
        ],
    )
    assert res.exit_code == 0, res.output
    text = out.read_text()
    assert text.endswith("\n")
    data = json.loads(text)
    assert data["regime"] == "NEUTRAL" and len(data["holdings"]) == 3
    assert data["holdings"][0]["concentration"] == "trim"
    assert res.output.startswith("review: 3 holdings, 0 data gaps, ")
    assert "$" not in res.output and "5000" not in res.output
    assert len(ROOTS) == 1
    root = Path(ROOTS[0])
    assert root.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
    assert not root.exists()
