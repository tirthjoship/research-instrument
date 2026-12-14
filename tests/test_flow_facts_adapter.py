"""YFinanceFlowFactsAdapter: stub Ticker objects, no network."""

import math
from datetime import date, datetime
from typing import Any

import pandas as pd
import pytest

from adapters.data.flow_facts_adapter import YFinanceFlowFactsAdapter

AS_OF = date(2026, 6, 30)


class StubTicker:
    def __init__(self, **attrs: Any) -> None:
        self._a = attrs
        self.option_calls = 0

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        v = self._a.get(name)
        if isinstance(v, Exception):
            raise v
        if v is None:
            raise AttributeError(name)
        return v

    def option_chain(self, expiry: str) -> Any:
        self.option_calls += 1
        return self._a["chain"]


class Chain:
    calls = pd.DataFrame({"openInterest": [100.0, 100.0]})
    puts = pd.DataFrame({"openInterest": [50.0, 100.0]})


INFO = {
    "heldPercentInstitutions": 0.62,
    "shortPercentOfFloat": 0.04,
    "sharesShort": 1150,
    "sharesShortPriorMonth": 1000,
    "dateShortInterest": int(datetime(2026, 6, 15).timestamp()),
}


def _full(**over: Any) -> StubTicker:
    attrs: dict[str, Any] = dict(
        info=INFO,
        institutional_holders=pd.DataFrame(
            {
                "Shares": [300, 100],
                "pctChange": [0.02, -0.06],
                "Date Reported": pd.to_datetime(["2026-03-31", "2026-03-15"]),
            }
        ),
        insider_transactions=pd.DataFrame(
            {
                "Start Date": pd.to_datetime(
                    ["2026-05-01", "2026-04-01", "2026-07-15", "2025-10-01"]
                ),
                "Shares": [100, 40, 9999, 5000],
                "Text": [
                    "Sale at price 10",
                    "Purchase at price 9",
                    "Sale at price 8",
                    "Sale at price 7",
                ],
            }
        ),
        eps_trend=pd.DataFrame({"current": [1.1], "30daysAgo": [1.0]}, index=["0y"]),
        calendar={"Earnings Date": [date(2026, 5, 1), date(2026, 7, 20)]},
        options=("2026-07-17",),
        chain=Chain(),
    )
    attrs.update(over)
    return StubTicker(**attrs)


def _adapter(t: StubTicker) -> YFinanceFlowFactsAdapter:
    return YFinanceFlowFactsAdapter(ticker_factory=lambda s: t, today=lambda: AS_OF)


def test_flow_facts_full_and_units() -> None:
    f = _adapter(_full()).flow_facts("AAPL", AS_OF)
    assert f.inst_held_pct == pytest.approx(62.0)
    assert f.inst_top_holders_change_pct == pytest.approx((300 * 2 + 100 * -6) / 400)
    assert f.inst_report_date == date(2026, 3, 31)
    assert f.short_pct_float == pytest.approx(0.04)
    assert f.short_change_pct == pytest.approx(0.15)
    assert f.short_as_of == date(2026, 6, 15)
    assert (
        f.insider_net_shares_6m == -60.0
    )  # -100 sale +40 purchase; future & old rows ignored
    assert f.put_call_oi == pytest.approx(0.75)
    assert f.eps_revision_30d_pct == pytest.approx(10.0)
    assert f.next_earnings == date(2026, 7, 20)
    assert f.facts_as_of == AS_OF


def test_flow_facts_partial() -> None:
    t = _full(institutional_holders=RuntimeError("boom"))
    f = _adapter(t).flow_facts("AAPL", AS_OF)
    assert f.inst_held_pct is not None
    assert f.inst_top_holders_change_pct is None
    assert f.inst_report_date is None


def test_flow_facts_tsx_skips_options() -> None:
    t = _full()
    f = _adapter(t).flow_facts("RY.TO", AS_OF)
    assert t.option_calls == 0
    assert f.put_call_oi is None


def test_insider_window_excludes_future_rows() -> None:
    t = _full(
        insider_transactions=pd.DataFrame(
            {
                "Start Date": pd.to_datetime(["2026-07-01"]),
                "Shares": [500],
                "Text": ["Purchase at price 5"],
            }
        )
    )
    assert _adapter(t).flow_facts("AAPL", AS_OF).insider_net_shares_6m is None


def test_everything_fails_gives_all_none() -> None:
    boom = RuntimeError("x")
    t = StubTicker(
        info=boom,
        institutional_holders=boom,
        insider_transactions=boom,
        eps_trend=boom,
        calendar=boom,
        options=boom,
    )
    f = _adapter(t).flow_facts("AAPL", AS_OF)
    assert f.ticker == "AAPL" and f.facts_as_of == AS_OF
    assert f.inst_held_pct is None and f.put_call_oi is None and f.next_earnings is None


def test_factory_raises_gives_all_none() -> None:
    def factory(s: str) -> Any:
        raise RuntimeError("no")

    f = YFinanceFlowFactsAdapter(ticker_factory=factory).flow_facts("AAPL", AS_OF)
    assert f.inst_held_pct is None


def test_nan_inf_normalised_to_none() -> None:
    info = dict(
        INFO, heldPercentInstitutions=float("nan"), shortPercentOfFloat=float("inf")
    )
    f = _adapter(_full(info=info)).flow_facts("AAPL", AS_OF)
    assert f.inst_held_pct is None and f.short_pct_float is None
    assert f.short_change_pct is not None and math.isfinite(f.short_change_pct)


def test_zero_prior_short_and_zero_eps_base() -> None:
    info = dict(INFO, sharesShortPriorMonth=0)
    t = _full(
        info=info,
        eps_trend=pd.DataFrame({"current": [1.0], "30daysAgo": [0.0]}, index=["0y"]),
    )
    f = _adapter(t).flow_facts("AAPL", AS_OF)
    assert f.short_change_pct is None and f.eps_revision_30d_pct is None


def test_short_interest_dated_after_as_of_ignored() -> None:
    info = dict(INFO, dateShortInterest=int(datetime(2026, 7, 10).timestamp()))
    f = _adapter(_full(info=info)).flow_facts("AAPL", AS_OF)
    assert (
        f.short_pct_float is None
        and f.short_change_pct is None
        and f.short_as_of is None
    )


def test_past_as_of_drops_snapshot_only_fields() -> None:
    past = date(2026, 6, 30)
    t = _full(
        institutional_holders=pd.DataFrame(
            {
                "Shares": [300, 100],
                "pctChange": [0.02, -0.06],
                "Date Reported": [pd.Timestamp("2026-03-31"), pd.NaT],
            }
        )
    )
    f = YFinanceFlowFactsAdapter(
        ticker_factory=lambda s: t, today=lambda: date(2026, 12, 13)
    ).flow_facts("AAPL", past)
    assert f.inst_held_pct is None
    assert f.eps_revision_30d_pct is None and f.next_earnings is None
    assert f.put_call_oi is None and t.option_calls == 0
    # dated facts kept
    assert f.short_pct_float == pytest.approx(0.04) and f.short_as_of == date(
        2026, 6, 15
    )
    assert f.insider_net_shares_6m == -60.0
    assert f.inst_top_holders_change_pct == pytest.approx(2.0)  # undated row skipped
    assert f.inst_report_date == date(2026, 3, 31)


def test_past_as_of_undated_short_interest_dropped() -> None:
    info = {k: v for k, v in INFO.items() if k != "dateShortInterest"}
    f = YFinanceFlowFactsAdapter(
        ticker_factory=lambda s: _full(info=info), today=lambda: date(2026, 12, 13)
    ).flow_facts("AAPL", date(2026, 6, 30))
    assert f.short_pct_float is None and f.short_change_pct is None


def test_pauses_between_tickers_with_injected_sleep() -> None:
    """Final review I4: paced fetching, n tickers -> n-1 pauses."""
    slept: list[float] = []
    a = YFinanceFlowFactsAdapter(
        lambda t: _full(),
        today=lambda: AS_OF,
        pause_s=0.4,
        sleep=slept.append,
    )
    for t in ("AAA", "BBB", "CCC"):
        a.flow_facts(t, AS_OF)
    assert slept == [0.4, 0.4]


def test_same_day_cache_skips_refetch_and_pause() -> None:
    calls: list[str] = []
    slept: list[float] = []

    def factory(t: str) -> StubTicker:
        calls.append(t)
        return _full()

    a = YFinanceFlowFactsAdapter(factory, today=lambda: AS_OF, sleep=slept.append)
    first = a.flow_facts("AAA", AS_OF)
    again = a.flow_facts("AAA", AS_OF)
    assert again == first
    assert calls == ["AAA"] and slept == []
    a.flow_facts("AAA", date(2026, 6, 29))  # a different as_of is fetched
    assert calls == ["AAA", "AAA"] and slept == [0.4]
