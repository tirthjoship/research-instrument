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
    names = [*held, *(extra or []), "SPY", "^TNX", "UUP", "XLK", "XLF"]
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
    r = _run(_uc(bars), positions={"AAA": (10.0, 10 * last / 1.25), "BBB": (5.0, 0.0)})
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
    bars = _universe(HELD, ["N1", "N2", "N3"])
    cands = [_cand("AAA", 9.0), _cand("N1", 1.00), _cand("N2", 1.02), _cand("N3", 0.5)]
    r = _run(_uc(bars), cands=cands)
    tick = [i.ticker for i in r.ideas]
    assert "AAA" not in tick
    assert sorted(tick) == ["N1", "N2", "N3"]
    assert tick[-1] == "N3"
    n1, n2 = (next(i for i in r.ideas if i.ticker == t) for t in ("N1", "N2"))
    assert n1.max_corr_to_book_clusters is not None
    assert n2.max_corr_to_book_clusters is not None
    first_two = tick[:2]
    lower = (
        "N1" if n1.max_corr_to_book_clusters < n2.max_corr_to_book_clusters else "N2"
    )
    assert first_two[0] == lower  # composites within 0.05: lower correlation first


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
