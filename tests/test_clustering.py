import random
from datetime import date

import pytest

from domain.clustering import (
    CLUSTER_MIN_CORR,
    Cluster,
    aligned_returns,
    cluster_holdings,
    correlation,
)


def test_holiday_gap_is_not_a_zero_return():
    d = [date(2026, 1, i) for i in (2, 5, 6, 7)]
    us = {"SPY": [(x, 100 + i) for i, x in enumerate(d)]}
    ca = {"RY.TO": [(x, 50 + i) for i, x in enumerate(d) if x != date(2026, 1, 5)]}
    dates, rets, dropped = aligned_returns({**us, **ca}, min_days=1)
    assert date(2026, 1, 5) not in dates
    assert len(rets["SPY"]) == len(rets["RY.TO"]) == len(dates) - 1
    assert dropped == []


def test_short_history_ticker_is_dropped():
    d = [date(2026, 1, 1 + i) for i in range(10)]
    closes = {
        "A": [(x, 10.0 + i) for i, x in enumerate(d)],
        "NEW": [(x, 5.0 + i) for i, x in enumerate(d[:3])],
    }
    dates, rets, dropped = aligned_returns(closes, min_days=5)
    assert dropped == ["NEW"]
    assert "NEW" not in rets
    assert len(dates) == 10 and len(rets["A"]) == 9


def test_aligned_returns_empty_when_nothing_qualifies():
    assert aligned_returns({}, min_days=1) == ([], {}, [])


def test_zero_variance_correlation_is_none():
    assert correlation([0.0] * 30, [0.01 * i for i in range(30)]) is None


def test_short_correlation_is_none():
    assert (
        correlation([0.1 * i for i in range(10)], [0.2 * i for i in range(10)]) is None
    )


def test_perfect_correlation():
    a = [0.01 * i for i in range(30)]
    assert correlation(a, [2 * x + 1 for x in a]) == pytest.approx(1.0)


def test_semis_cluster_and_utility_stands_alone():
    rng = random.Random(7)
    n = 130
    factor = [rng.gauss(0, 0.02) for _ in range(n)]
    rets = {t: [f + rng.gauss(0, 0.004) for f in factor] for t in ("MU", "AMD", "NVDA")}
    rets["FTS.TO"] = [rng.gauss(0, 0.01) for _ in range(n)]
    clusters = cluster_holdings(
        rets, {"MU": 0.16, "AMD": 0.04, "NVDA": 0.03, "FTS.TO": 0.02}
    )
    assert clusters[0].members == ("AMD", "MU", "NVDA")
    assert clusters[0].id == 1
    assert clusters[0].book_share == pytest.approx(0.23)
    assert clusters[0].avg_corr is not None and clusters[0].avg_corr > CLUSTER_MIN_CORR
    assert any(c.members == ("FTS.TO",) for c in clusters)
    assert [c.id for c in clusters] == [1, 2]


def test_ticker_without_returns_is_singleton_with_no_corr():
    cl = cluster_holdings({}, {"NEW": 0.05})
    assert cl == [Cluster(1, ("NEW",), None, 0.05)]


def test_constant_series_is_singleton():
    rets = {"CASH": [0.0] * 40, "X": [0.01 * (i % 5) for i in range(40)]}
    cl = cluster_holdings(rets, {"CASH": 0.1, "X": 0.2})
    assert [c.members for c in cl] == [("X",), ("CASH",)]
