"""Weekly review use case: fakes only, fixed seeds, no network."""

from __future__ import annotations

import json
import random
from datetime import date, timedelta
from typing import Any

from application.weekly_review_use_case import (
    WeeklyReviewUseCase,
    review_from_dict,
    review_to_dict,
)
from domain.advisor import AdviceItem
from domain.ports import DailyBar
from tests.fakes.daily_bars_fake import FakeDailyBars
from tests.fakes.flow_facts_fake import FakeFlowFacts

AS_OF = date(2026, 12, 11)
N_DAYS = 300


def _days(n: int = N_DAYS) -> list[date]:
    out: list[date] = []
    d = AS_OF
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return sorted(out)


def _bars(seed: int, drift: float = 0.0008, vol: float = 0.01) -> list[DailyBar]:
    rng = random.Random(seed)
    px, rows = 100.0, []
    for d in _days():
        px *= 1.0 + drift + rng.gauss(0, vol)
        rows.append(DailyBar(d, px, 1_000_000.0 + rng.random() * 1000))
    return rows


def _universe(
    held: list[str], extra: list[str] | None = None
) -> dict[str, list[DailyBar]]:
    names = [*held, *(extra or []), "SPY", "^TNX", "UUP", "XLK", "XLF", "USDCAD=X"]
    return {n: _bars(i) for i, n in enumerate(names)}


def _item(kind: str, ticker: str | None, sector: str | None) -> AdviceItem:
    return AdviceItem(
        key=f"k|{kind}|{ticker or sector}",
        as_of="2026-12-11",
        kind=kind,
        ticker=ticker,
        sector=sector,
        account_type=None,
        currency=None,
        shares=None,
        amount_cad=None,
        reason="r",
        explainer="concentration",
        warnings=(),
        rules_version="advisor-v1",
    )


HELD = ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG", "HHH"]
WEIGHTS = {
    "AAA": 0.16,
    "BBB": 0.14,
    "CCC": 0.13,
    "DDD": 0.12,
    "EEE": 0.11,
    "FFF": 0.10,
    "GGG": 0.09,
    "HHH": 0.08,
}
SECTORS = {
    t: "Information Technology" if i < 4 else "Financials" for i, t in enumerate(HELD)
}


def _uc(
    bars: dict[str, list[DailyBar]], ticks: list[float] | None = None
) -> WeeklyReviewUseCase:
    it = iter(ticks or [])
    clock = (lambda: next(it)) if ticks else None
    if clock:
        return WeeklyReviewUseCase(FakeDailyBars(bars), FakeFlowFacts({}), clock)
    return WeeklyReviewUseCase(FakeDailyBars(bars), FakeFlowFacts({}))


def _run(
    uc: WeeklyReviewUseCase,
    preview: list[AdviceItem] | None = None,
    cands: list[dict[str, Any]] | None = None,
    weights: dict[str, float] | None = None,
    positions: dict[str, tuple[float, float]] | None = None,
) -> Any:
    return uc.run(
        weights=weights or WEIGHTS,
        sectors=SECTORS,
        positions=positions or {},
        preview_advice=preview or [],
        screen_candidates=cands or [],
        regime="NEUTRAL",
        as_of=AS_OF,
    )


def test_look_into_has_five_and_uses_stake() -> None:
    r = _run(_uc(_universe(HELD)), [_item("trim", "AAA", None)])
    assert len(r.look_into) == 5
    assert r.look_into[0] == "AAA"
    assert [h.rank for h in r.holdings if h.ticker == "AAA"] == [1]
    assert sum(h.rank is not None for h in r.holdings) == 5
    assert [h.weight for h in r.holdings] == sorted(WEIGHTS.values(), reverse=True)


def test_near_limit_raises_stake_and_rank() -> None:
    uc = _uc(_universe(HELD))
    base = _run(uc)
    hit = _run(_uc(_universe(HELD)), [_item("trim", "HHH", None)])
    b = {h.ticker: h for h in base.holdings}["HHH"]
    a = {h.ticker: h for h in hit.holdings}["HHH"]
    assert a.stake > b.stake
    assert "HHH" not in base.look_into
    assert "HHH" in hit.look_into
    assert a.rank is not None


def test_missing_bars_become_data_gaps_not_signals() -> None:
    bars = _universe(HELD)
    for t in ("FFF", "GGG", "HHH"):
        del bars[t]
    r = _run(_uc(bars))
    assert r.data_gaps == ("FFF", "GGG", "HHH")
    by = {h.ticker: h for h in r.holdings}
    for t in r.data_gaps:
        assert by[t].below_trend is None
        assert by[t].split is None
        assert by[t].unrealized_pct is None
    assert len(r.look_into) == 5


def test_concentration_from_preview_items() -> None:
    preview = [
        _item("stop_adding", None, "Financials"),
        _item("trim", "AAA", None),
        _item("stop_adding", "BBB", None),
        _item("route", "VOO", None),
    ]
    by = {
        h.ticker: h.concentration for h in _run(_uc(_universe(HELD)), preview).holdings
    }
    assert by["AAA"] == "trim"
    assert by["BBB"] == "stop_adding"
    assert by["CCC"] == "ok"
    assert all(by[t] == "stop_adding" for t in ("EEE", "FFF", "GGG", "HHH"))


def test_unrealized_pct_and_trend_facts() -> None:
    bars = _universe(HELD)
    last = bars["AAA"][-1].close
    fx = bars["USDCAD=X"][-1].close
    r = _run(
        _uc(bars), positions={"AAA": (10.0, 10 * last * fx / 1.25), "BBB": (5.0, 0.0)}
    )
    by = {h.ticker: h for h in r.holdings}
    assert abs(by["AAA"].unrealized_pct - 0.25) < 1e-9  # type: ignore[operator]
    assert by["BBB"].unrealized_pct is None
    assert by["CCC"].unrealized_pct is None
    assert by["AAA"].below_trend in (True, False)
    assert by["AAA"].split is not None


def test_short_history_has_no_trend_or_split() -> None:
    bars = _universe(HELD)
    bars["AAA"] = bars["AAA"][-50:]
    h = {x.ticker: x for x in _run(_uc(bars)).holdings}["AAA"]
    assert h.below_trend is None and h.split is None
    assert h.cluster_id >= 1


def _cand(t: str, c: float) -> dict[str, Any]:
    return {"ticker": t, "composite": c, "why": f"{t} why", "already_held": False}


def test_ideas_exclude_held_and_prefer_diversifiers() -> None:
    bars = _universe(HELD, ["N1", "N2"])
    rng = random.Random(99)
    # N2 is a near-copy of AAA (high correlation); N1 is independent.
    bars["N2"] = [
        DailyBar(b.day, b.close * (1.0 + rng.gauss(0, 0.0005)), b.volume)
        for b in bars["AAA"]
    ]
    cands = [_cand("AAA", 9.0), _cand("N2", 1.04), _cand("N1", 1.00)]
    r = _run(_uc(bars), cands=cands)
    tick = [i.ticker for i in r.ideas]
    assert "AAA" not in tick
    n1, n2 = (next(i for i in r.ideas if i.ticker == t) for t in ("N1", "N2"))
    assert n1.max_corr_to_book_clusters is not None
    assert n2.max_corr_to_book_clusters is not None
    assert n2.max_corr_to_book_clusters > n1.max_corr_to_book_clusters
    assert tick == ["N1", "N2"]  # lower composite but diversifier, within 0.05


def test_usd_holding_unrealized_via_fx_and_disposition() -> None:
    bars = _universe(HELD)
    last = bars["AAA"][-1].close
    fx = bars["USDCAD=X"][-1].close
    # book value 20% above the CAD market value -> unrealized -16.7%
    cost = 10 * last * fx * 1.2
    r = _run(_uc(bars), positions={"AAA": (10.0, cost)})
    h = {x.ticker: x for x in r.holdings}["AAA"]
    assert h.unrealized_pct is not None
    assert abs(h.unrealized_pct - (1 / 1.2 - 1)) < 1e-9
    assert h.below_trend is not None
    sig_disp = h.below_trend and h.unrealized_pct < 0
    base = _run(_uc(_universe(HELD)))
    # disposition feeds stake: equals base stake plus 1 * weight when True
    base_h = {x.ticker: x for x in base.holdings}["AAA"]
    assert (h.stake > base_h.stake) == bool(sig_disp)


def test_cad_ticker_needs_no_fx() -> None:
    bars = _universe(["XAA.TO", *HELD[1:]])
    del bars["USDCAD=X"]
    w = {"XAA.TO": 0.5, "BBB": 0.5}
    last = bars["XAA.TO"][-1].close
    r = WeeklyReviewUseCase(FakeDailyBars(bars), FakeFlowFacts({})).run(
        weights=w,
        sectors={},
        positions={"XAA.TO": (4.0, 4 * last / 1.1)},
        preview_advice=[],
        screen_candidates=[],
        regime="x",
        as_of=AS_OF,
    )
    h = {x.ticker: x for x in r.holdings}["XAA.TO"]
    assert h.unrealized_pct is not None and abs(h.unrealized_pct - 0.1) < 1e-9


def test_usd_without_fx_bar_is_none() -> None:
    bars = _universe(HELD)
    del bars["USDCAD=X"]
    last = bars["AAA"][-1].close
    r = _run(_uc(bars), positions={"AAA": (10.0, 10 * last)})
    h = {x.ticker: x for x in r.holdings}["AAA"]
    assert h.unrealized_pct is None


class _LeakyBars:
    """Port that ignores the end date and returns a future bar."""

    def __init__(self, bars: dict[str, list[DailyBar]]) -> None:
        self._bars = bars

    def daily_bars(
        self, tickers: list[str], start: date, end: date
    ) -> dict[str, list[DailyBar]]:
        return {t: self._bars[t] for t in tickers if t in self._bars}


def test_future_bars_are_dropped() -> None:
    bars = _universe(HELD)
    clean = _run(WeeklyReviewUseCase(_LeakyBars(_universe(HELD)), FakeFlowFacts({})))
    future = AS_OF + timedelta(days=3)
    bars["AAA"] = [*bars["AAA"], DailyBar(future, 1.0, 1.0)]
    bars["USDCAD=X"] = [*bars["USDCAD=X"], DailyBar(future, 50.0, 1.0)]
    last = bars["AAA"][-2].close
    r = _run(
        WeeklyReviewUseCase(_LeakyBars(bars), FakeFlowFacts({})),
        positions={"AAA": (10.0, 10 * last * bars["USDCAD=X"][-2].close)},
    )
    h = {x.ticker: x for x in r.holdings}["AAA"]
    assert h.unrealized_pct is not None and abs(h.unrealized_pct) < 1e-9
    assert h.split == {x.ticker: x for x in clean.holdings}["AAA"].split


def test_round_trip_dict() -> None:
    r = _run(
        _uc(_universe(HELD, ["N1"])),
        [_item("trim", "AAA", None)],
        [_cand("N1", 1.0)],
    )
    d = review_to_dict(r)
    d2 = json.loads(json.dumps(d, sort_keys=True))
    assert review_from_dict(d2) == r
    assert review_to_dict(review_from_dict(d2)) == d


def test_metrics_record_each_step() -> None:
    r = _run(_uc(_universe(HELD), ticks=[0.0, 1.0, 1.0, 3.0, 3.0, 6.0]))
    m = r.metrics
    assert m["bars_s"] == 1.0 and m["facts_s"] == 2.0 and m["analytics_s"] == 3.0
    assert m["bars_tickers"] == float(len(_universe(HELD)))
    assert m["facts_tickers"] == float(len(HELD))
    assert r.rules_version and r.regime == "NEUTRAL" and r.as_of == "2026-12-11"


def test_metrics_count_holdings_with_no_flow_facts() -> None:
    """Final review I4: throttled/empty FlowFacts are visible as a metric."""
    from domain.money_flow import FlowFacts

    some = sorted(HELD)[0]
    facts = {some: FlowFacts(ticker=some, facts_as_of=AS_OF, put_call_oi=0.8)}
    uc = WeeklyReviewUseCase(FakeDailyBars(_universe(HELD)), FakeFlowFacts(facts))
    m = _run(uc).metrics
    assert m["facts_unavailable"] == float(len(HELD) - 1)


def test_holdings_carry_a_trend_path_for_the_card_chart() -> None:
    r = _run(_uc(_universe(HELD)))
    h = r.holdings[0]
    assert len(h.trend_closes) == len(h.trend_sma) > 0
    back = review_from_dict(json.loads(json.dumps(review_to_dict(r))))
    assert back.holdings[0].trend_closes == h.trend_closes


def test_old_review_json_without_trend_path_still_loads() -> None:
    d = review_to_dict(_run(_uc(_universe(HELD))))
    for h in d["holdings"]:
        h.pop("trend_closes"), h.pop("trend_sma")
    assert review_from_dict(d).holdings[0].trend_closes == ()


def test_chart_gets_a_year_while_analytics_keep_their_400_day_window() -> None:
    from application.weekly_review_use_case import BAR_WINDOW_DAYS, CHART_WINDOW_DAYS

    def long_bars(seed: int) -> list[DailyBar]:
        rng = random.Random(seed)
        px, rows = 100.0, []
        for d in _days(500):
            px *= 1.0 + 0.0008 + rng.gauss(0, 0.01)
            rows.append(DailyBar(d, px, 1_000_000.0 + rng.random() * 1000))
        return rows

    long = {t: long_bars(i) for i, t in enumerate(_universe(HELD))}  # 500 sessions
    fake = FakeDailyBars(long)
    r = WeeklyReviewUseCase(fake, FakeFlowFacts({})).run(
        weights=WEIGHTS,
        sectors=SECTORS,
        positions={},
        preview_advice=[],
        screen_candidates=[],
        regime="NEUTRAL",
        as_of=_days(500)[-1],
    )
    _, start, end = fake.calls[0]
    assert (end - start).days == CHART_WINDOW_DAYS > BAR_WINDOW_DAYS
    assert len(r.holdings[0].trend_closes) == 52
    # Same analytics as feeding only the last BAR_WINDOW_DAYS of bars.
    cut = end - timedelta(days=BAR_WINDOW_DAYS)
    short = {t: [b for b in rows if b.day >= cut] for t, rows in long.items()}
    r2 = WeeklyReviewUseCase(FakeDailyBars(short), FakeFlowFacts({})).run(
        weights=WEIGHTS,
        sectors=SECTORS,
        positions={},
        preview_advice=[],
        screen_candidates=[],
        regime="NEUTRAL",
        as_of=end,
    )
    assert r.clusters == r2.clusters
    assert [h.split for h in r.holdings] == [h.split for h in r2.holdings]
    assert [h.below_trend for h in r.holdings] == [h.below_trend for h in r2.holdings]
    assert [h.rel_accumulation for h in r.holdings] == [
        h.rel_accumulation for h in r2.holdings
    ]
    assert (r.ideas, r.data_gaps, r.look_into) == (r2.ideas, r2.data_gaps, r2.look_into)
