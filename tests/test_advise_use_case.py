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


# --- routing: idle cash, owner-accepted glide sales, effective targets -------


def _routes(rep) -> dict[str, object]:
    return {i.key: i for i in rep.items if i.kind == "route"}


def test_idle_cash_routed_per_account_currency(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path, fx=2.0)
    cash = [
        CashBalance("TFSA", "USD", 500.0),
        CashBalance("RRSP", "CAD", 300.0),
        CashBalance("FHSA", "CAD", 0.0),
    ]
    rep = uc.run(_book(), cash, {}, AS_OF, AS_OF)
    routes = _routes(rep)
    usd = routes[f"{AS_OF}|route|cash:TFSA:USD"]
    cad = routes[f"{AS_OF}|route|cash:RRSP:CAD"]
    assert usd.amount_cad == pytest.approx(1000.0)
    assert (usd.currency, usd.account_type, usd.ticker) == ("USD", "TFSA", "VOO")
    assert cad.amount_cad == pytest.approx(300.0) and cad.ticker == "VFV.TO"
    assert not any("cash:FHSA" in k for k in routes)


def test_idle_cash_not_rerouted_while_open(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path)
    cash = [CashBalance("TFSA", "CAD", 300.0)]
    uc.run(_book(), cash, {}, AS_OF, AS_OF)
    later = AS_OF + timedelta(days=7)
    rep = uc.run(_book(), cash, {}, later, later)
    assert not any("cash:TFSA:CAD" in k for k in _routes(rep))
    first = f"{AS_OF}|route|cash:TFSA:CAD"
    ledger.record_decision(first, "declined", None, "", later)
    later2 = later + timedelta(days=7)
    rep2 = uc.run(_book(), cash, {}, later2, later2)
    assert f"{later2}|route|cash:TFSA:CAD" in _routes(rep2)


def _seed_glide(ledger: AdvisorLedger, action: str, shares: float | None) -> str:
    key = "2026-11-02|glide|BBB.TO|None"
    ledger.append(
        "advice",
        [
            {
                "key": key,
                "as_of": "2026-11-02",
                "kind": "glide",
                "ticker": "BBB.TO",
                "rules_version": "advisor-v1",
            }
        ],
    )
    ledger.record_decision(key, action, shares, "", date(2026, 11, 3))
    return key


def test_accepted_glide_sale_routed_once(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path)
    gk = _seed_glide(ledger, "accepted", 4.0)
    rep = uc.run(_book(), [], {}, AS_OF, AS_OF)
    route = _routes(rep)[f"{AS_OF}|route|glide:{gk}"]
    assert route.amount_cad == pytest.approx(400.0)  # 4 shares x 100 CAD
    assert (route.currency, route.account_type) == ("CAD", "TFSA")
    later = AS_OF + timedelta(days=7)
    rep2 = uc.run(_book(), [], {}, later, later)
    assert not any("glide:" in k for k in _routes(rep2))


def test_declined_glide_not_routed_and_missing_shares_warned(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path)
    _seed_glide(ledger, "declined", None)
    rep = uc.run(_book(), [], {}, AS_OF, AS_OF)
    assert not any("glide:" in k for k in _routes(rep))

    uc2, ledger2 = _uc(tmp_path / "b")
    gk = _seed_glide(ledger2, "accepted", None)
    rep2 = uc2.run(_book(), [], {}, AS_OF, AS_OF)
    assert not any("glide:" in k for k in _routes(rep2))
    assert f"glide_route_no_shares:{gk}" in rep2.warnings


def test_routing_uses_effective_targets(tmp_path: Path) -> None:
    from domain.advisor import TIER_TARGETS, Tier

    uc, ledger = _uc(tmp_path)
    rep = uc.run(_book(), [], {}, AS_OF, AS_OF)
    assert rep.targets == TIER_TARGETS
    assert all(r.ticker == "VFV.TO" for r in _routes(rep).values())

    uc2, ledger2 = _uc(tmp_path / "b")
    ledger2.append(
        "tier_reviews",
        [
            {
                "key": "2026Q2",
                "as_of": "2026-07-02",
                "targets": {"core": 0.3, "dynamic": 0.5, "moonshot": 0.2},
            },
            {
                "key": "2026Q3",
                "as_of": "2026-10-02",
                "targets": {"core": 0.1, "dynamic": 0.5, "moonshot": 0.4},
            },
        ],
    )
    rep2 = uc2.run(_book(), [], {}, AS_OF, AS_OF)
    assert rep2.targets == {Tier.CORE: 0.1, Tier.DYNAMIC: 0.5, Tier.MOONSHOT: 0.4}
    routes = list(_routes(rep2).values())
    assert routes and all(r.ticker is None for r in routes)
    assert all("moonshot" in r.reason for r in routes)


def test_review_dated_after_run_is_ignored_until_its_date(tmp_path: Path) -> None:
    from domain.advisor import TIER_TARGETS

    uc, ledger = _uc(tmp_path)
    ledger.append(
        "tier_reviews",
        [
            {
                "key": "2026Q4",
                "as_of": "2026-12-20",
                "targets": {"core": 0.1, "dynamic": 0.5, "moonshot": 0.4},
            }
        ],
    )
    assert uc.run(_book(), [], {}, AS_OF, AS_OF).targets == TIER_TARGETS


def test_glide_decision_dated_after_run_is_not_routed(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path)
    _seed_glide(ledger, "accepted", 4.0)  # decision dated 2026-11-03
    early = date(2026, 11, 2)
    rep = uc.run(_book(), [], {}, early, early)
    assert not any("glide:" in k for k in _routes(rep))


def _seed_open_trim_route(ledger: AdvisorLedger, amount: float) -> None:
    ledger.append(
        "advice",
        [
            {
                "key": "2026-12-01|route|2026-12-01|trim|ZZZ|TFSA",
                "as_of": "2026-12-01",
                "kind": "route",
                "account_type": "TFSA",
                "currency": "USD",
                "amount_cad": amount,
                "rules_version": "advisor-v1",
            }
        ],
    )


def test_cash_netted_against_open_trim_route(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path, fx=2.0)
    _seed_open_trim_route(ledger, 1000.0)
    rep = uc.run(_book(), [CashBalance("TFSA", "USD", 500.0)], {}, AS_OF, AS_OF)
    assert not any("cash:TFSA:USD" in k for k in _routes(rep))


def test_cash_above_open_trim_route_routes_remainder(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path, fx=2.0)
    _seed_open_trim_route(ledger, 1000.0)
    rep = uc.run(_book(), [CashBalance("TFSA", "USD", 750.0)], {}, AS_OF, AS_OF)
    route = _routes(rep)[f"{AS_OF}|route|cash:TFSA:USD"]
    assert route.amount_cad == pytest.approx(500.0)


def test_cash_netted_against_same_run_glide_route(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path)
    gk = _seed_glide(ledger, "accepted", 4.0)  # 400 CAD in TFSA
    rep = uc.run(_book(), [CashBalance("TFSA", "CAD", 400.0)], {}, AS_OF, AS_OF)
    routes = _routes(rep)
    assert f"{AS_OF}|route|glide:{gk}" in routes
    assert not any("cash:TFSA:CAD" in k for k in routes)


# --- open items and blocking -------------------------------------------------


def test_undecided_glide_does_not_silence_concentration_trim(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path)
    ledger.append(
        "advice",
        [
            {
                "key": "2026-11-02|glide|AAA.TO|None",
                "as_of": "2026-11-02",
                "kind": "glide",
                "ticker": "AAA.TO",
                "rules_version": "advisor-v1",
            }
        ],
    )
    rep = uc.run(_book(), [], {}, AS_OF, AS_OF)
    assert any(i.kind == "trim" and i.ticker == "AAA.TO" for i in rep.items)


def test_report_lists_open_items_from_earlier_runs(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path)
    uc.run(_book(), [], {}, AS_OF, AS_OF)
    trim_key = next(r["key"] for r in ledger.read("advice") if r["kind"] == "trim")
    later = AS_OF + timedelta(days=7)
    rep = uc.run(_book(), [], {}, later, later)
    by_key = {o.key: o for o in rep.open_items}
    assert trim_key in by_key
    o = by_key[trim_key]
    assert (o.kind, o.ticker, o.account_type, o.issued) == (
        "trim",
        "AAA.TO",
        "RRSP",
        AS_OF.isoformat(),
    )


def test_trim_in_currency_without_core_etf_warns_not_crash(tmp_path: Path) -> None:
    uc, ledger = _uc(tmp_path)
    book = _book() + [Holding("BIG.NS", 1000.0, 100.0, "RRSP", currency="INR")]
    rep = uc.run(book, [], {}, AS_OF, AS_OF)
    assert any(i.kind == "trim" and i.ticker == "BIG.NS" for i in rep.items)
    assert "no_core_etf:INR" in rep.warnings
    assert not any(i.kind == "route" and i.currency == "INR" for i in rep.items)


def test_only_concentration_cards_speak_of_trimming() -> None:
    ex = load_explainers()
    assert ex["risk_trim"]["title"] == "Sell-side risk flag"
    assert "TRIM, REDUCE or REVIEW" in str(ex["glide"]["evidence"])
    for key, entry in ex.items():
        if key in ("concentration", "sector_concentration"):
            continue
        action = str(entry["typical_action"]).lower()
        assert "trim" not in action, key


def test_rerun_in_same_month_issues_no_second_sector_trim(tmp_path: Path) -> None:
    """Regression: the open sector trim used to come off the sector weight, and a
    rerun trimmed the next-largest name in the same sector again."""

    class _TechByPrefix:
        def sector(self, ticker: str) -> str:
            return "Tech" if ticker.startswith("T") else f"Other-{ticker}"

    ledger = AdvisorLedger(str(tmp_path / "ledger"))
    risk = HoldingsRiskAssessmentUseCase(_provider, FakeNarrator())
    uc = AdviseUseCase(risk, _TechByPrefix(), _Caps(), ledger, lambda: 1.35)
    # Tech 48% of the book across four names at 12% each: no stock rule fires.
    book = [Holding(f"T{i}.TO", 12.0, 1000.0, "TFSA") for i in range(4)] + [
        Holding(f"O{i}.TO", 13.0, 1000.0, "TFSA") for i in range(4)
    ]
    first = [i for i in uc.run(book, [], {}, AS_OF, AS_OF).items if i.kind == "trim"]
    assert [(i.ticker, i.sector) for i in first] == [("T0.TO", "Tech")]
    later = AS_OF + timedelta(days=7)
    again = uc.run(book, [], {}, later, later).items
    assert [i for i in again if i.kind == "trim"] == []


def test_rerun_reissuing_a_voided_key_warns(tmp_path: Path) -> None:
    """A voided key can't be written again (append-only dedupe), so a same-day
    rerun that re-issues it must say so instead of showing undecidable advice."""

    class _TechByPrefix:
        def sector(self, ticker: str) -> str:
            return "Tech" if ticker.startswith("T") else f"Other-{ticker}"

    ledger = AdvisorLedger(str(tmp_path / "ledger"))
    risk = HoldingsRiskAssessmentUseCase(_provider, FakeNarrator())
    uc = AdviseUseCase(risk, _TechByPrefix(), _Caps(), ledger, lambda: 1.35)
    book = [Holding(f"T{i}.TO", 12.0, 1000.0, "TFSA") for i in range(4)] + [
        Holding(f"O{i}.TO", 13.0, 1000.0, "TFSA") for i in range(4)
    ]
    (trim,) = [i for i in uc.run(book, [], {}, AS_OF, AS_OF).items if i.kind == "trim"]
    ledger.void(trim.key, "test", AS_OF)
    again = uc.run(book, [], {}, AS_OF, AS_OF)
    assert f"voided_key_reissued:{trim.key}" in again.warnings
