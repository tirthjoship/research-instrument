"""AdviseUseCase: ledger writes, exclusions, stale, idempotency, closures, explainers."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from application.advise_use_case import AdviseUseCase, load_explainers
from application.advisor_inputs import CashBalance
from application.advisor_ledger import AdvisorLedger
from application.holdings_reader import Holding
from application.holdings_risk import HoldingsRiskAssessmentUseCase
from application.narrator import FakeNarrator

AS_OF = date(2026, 12, 7)
PRICES = {"AAA.TO": 100.0, "BBB.TO": 100.0, "ARKK": 50.0}


def _provider(ticker: str) -> list[tuple[datetime, float]]:
    if ticker == "NOHIST.TO":
        return [(datetime(2026, 12, 1), 10.0)]
    px = {"USDCAD=X": 1.35, "SPY": 400.0}.get(ticker, PRICES.get(ticker, 10.0))
    end = datetime(AS_OF.year, AS_OF.month, AS_OF.day)
    return [(end - timedelta(days=259 - i), px) for i in range(260)]


def _no_fx_provider(ticker: str) -> list[tuple[datetime, float]]:
    return [] if ticker == "USDCAD=X" else _provider(ticker)


class _Sectors:
    def sector(self, ticker: str) -> str:
        return {"AAA.TO": "Tech", "BBB.TO": "Energy"}.get(ticker, "Unknown")


class _Caps:
    def market_cap_usd(self, ticker: str) -> float | None:
        return 5e9


def _uc(
    tmp_path: Path, provider=_provider, fx: float | None = 1.35
) -> tuple[AdviseUseCase, AdvisorLedger]:
    ledger = AdvisorLedger(str(tmp_path / "ledger"))
    risk = HoldingsRiskAssessmentUseCase(provider, FakeNarrator())
    return AdviseUseCase(risk, _Sectors(), _Caps(), ledger, lambda: fx), ledger


def _book(aaa: float = 100.0) -> list[Holding]:
    return [
        Holding("AAA.TO", aaa, 5000.0, "RRSP"),
        Holding("BBB.TO", 10.0, 800.0, "TFSA"),
    ]


def test_happy_path_writes_advice_snapshot_membership(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path)
    rep = uc.run(_book(), [], {}, AS_OF, AS_OF)
    kinds = {i.kind for i in rep.items}
    assert {"trim", "route"} <= kinds
    assert not rep.stale
    assert len(ledger.read("advice")) == len(rep.items)
    trim = next(r for r in ledger.read("advice") if r["kind"] == "trim")
    assert trim["quantity_before"] == 100.0
    snap = ledger.read("book_snapshots")
    assert len(snap) == 1 and snap[0]["key"] == AS_OF.isoformat()
    assert snap[0]["total_cad"] == pytest.approx(11000.0)
    mem = ledger.read("tier_membership")
    assert mem[0]["key"] == "2026Q4"
    assert rep.ticker_weights["AAA.TO"] == pytest.approx(10000 / 11000)


def test_missing_value_line_excluded_and_warned(tmp_path: Path) -> None:
    uc, _ = _uc(tmp_path, provider=_no_fx_provider)
    book = _book() + [
        Holding("ARKK", 5.0, 100.0, "TFSA", currency="USD"),
        Holding("NOHIST.TO", 1.0, 5.0, "RRSP"),
    ]
    rep = uc.run(book, [CashBalance("TFSA", "USD", 100.0)], {}, AS_OF, AS_OF)
    assert "no_value:ARKK:TFSA" in rep.warnings
    assert "no_value:NOHIST.TO:RRSP" in rep.warnings
    assert "ARKK" not in rep.ticker_weights
    # USD cash (100 * 1.35) still counts; the unvalued lines count as nothing.
    assert rep.ticker_weights["AAA.TO"] == pytest.approx(10000 / 11135)


def test_usd_cash_without_fx_warned_and_excluded(tmp_path: Path) -> None:
    uc, _ = _uc(tmp_path, fx=None)
    rep = uc.run(_book(), [CashBalance("TFSA", "USD", 500.0)], {}, AS_OF, AS_OF)
    assert any(w.startswith("no_fx_cash") for w in rep.warnings)
    assert rep.ticker_weights["AAA.TO"] == pytest.approx(10000 / 11000)


def test_cash_counts_in_book_total(tmp_path: Path) -> None:
    uc, _ = _uc(tmp_path, fx=2.0)
    rep = uc.run(_book(), [CashBalance("TFSA", "USD", 500.0)], {}, AS_OF, AS_OF)
    assert rep.ticker_weights["AAA.TO"] == pytest.approx(10000 / 12000)


def test_stale_writes_nothing(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path)
    rep = uc.run(_book(), [], {}, AS_OF, AS_OF - timedelta(days=20))
    assert rep.stale and "stale_holdings" in rep.warnings
    assert not {"trim", "route", "glide"} & {i.kind for i in rep.items}
    for name in ("advice", "book_snapshots", "tier_membership", "closures"):
        assert ledger.read(name) == []


def test_stale_run_does_not_close_open_trim(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path)
    uc.run(_book(), [], {}, AS_OF, AS_OF)
    trim_key = next(r["key"] for r in ledger.read("advice") if r["kind"] == "trim")
    later = AS_OF + timedelta(days=30)
    uc.run(_book(aaa=70.0), [], {}, later, AS_OF)  # holdings 30 days old
    assert ledger.read("closures") == []
    assert trim_key in {r["key"] for r in ledger.open_items()}


def test_advise_idempotent_same_day(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path)
    uc.run(_book(), [], {}, AS_OF, AS_OF)
    counts = {n: len(ledger.read(n)) for n in ("advice", "book_snapshots")}
    uc.run(_book(), [], {}, AS_OF, AS_OF)
    assert counts == {n: len(ledger.read(n)) for n in counts}
    assert len(ledger.read("tier_membership")) == 1


def test_closure_when_quantity_drops(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path)
    uc.run(_book(), [], {}, AS_OF, AS_OF)
    trim_key = next(r["key"] for r in ledger.read("advice") if r["kind"] == "trim")
    later = AS_OF + timedelta(days=7)
    uc.run(_book(aaa=70.0), [], {}, later, later)
    closures = ledger.read("closures")
    assert [c["advice_key"] for c in closures] == [trim_key]
    assert closures[0]["reason"] == "holdings_changed"
    assert trim_key not in {r["key"] for r in ledger.open_items()}


def test_blocked_ticker_not_readvised_next_week(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path)
    uc.run(_book(), [], {}, AS_OF, AS_OF)
    later = AS_OF + timedelta(days=7)
    uc.run(_book(), [], {}, later, later)
    trims = [r for r in ledger.read("advice") if r["kind"] == "trim"]
    assert len(trims) == 1


def test_explainers_have_all_keys_with_sources() -> None:
    ex = load_explainers()
    expected = {
        "concentration",
        "sector_concentration",
        "tier_route",
        "glide",
        "risk_trim",
        "trend_break",
        "disposition_risk",
        "winner_past_stop",
        "moonshot_limit",
    }
    assert expected <= set(ex)
    for key in expected:
        entry = ex[key]
        for field in ("title", "what", "evidence", "typical_action"):
            assert str(entry[field]).strip(), (key, field)
        sources = entry["sources"]
        assert isinstance(sources, list) and sources
