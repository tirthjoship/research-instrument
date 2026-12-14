from __future__ import annotations

import math
import random

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from domain.variance_decomposition import (
    FACTOR_PROXIES,
    SECTOR_ETF,
    VarianceSplit,
    decompose,
    ols_r2,
)


def _series(seed: int, n: int = 250, sd: float = 0.01) -> list[float]:
    rng = random.Random(seed)
    return [rng.gauss(0, sd) for _ in range(n)]


def test_pure_market_stock_is_all_market():
    m = _series(3)
    y = [1.5 * x for x in m]
    s = decompose(y, m, None, None, None)
    assert s is not None
    assert s.market == pytest.approx(1.0, abs=1e-9)
    assert s.own == pytest.approx(0, abs=1e-9)


@settings(max_examples=40, deadline=None)
@given(
    seed=st.integers(0, 10_000),
    b=st.floats(-3, 3, allow_nan=False),
    c=st.floats(-3, 3, allow_nan=False),
    noise=st.floats(0.001, 0.05),
    use_sector=st.booleans(),
    use_rates=st.booleans(),
    use_usd=st.booleans(),
)
def test_shares_sum_to_one_and_are_non_negative(
    seed, b, c, noise, use_sector, use_rates, use_usd
):
    rng = random.Random(seed)
    n = 120
    m = [rng.gauss(0, 0.01) for _ in range(n)]
    sec = [rng.gauss(0, 0.01) for _ in range(n)]
    rt = [rng.gauss(0, 0.01) for _ in range(n)]
    fx = [rng.gauss(0, 0.01) for _ in range(n)]
    y = [b * m[i] + c * sec[i] + 0.5 * rt[i] + rng.gauss(0, noise) for i in range(n)]
    s = decompose(
        y,
        m,
        sec if use_sector else None,
        rt if use_rates else None,
        fx if use_usd else None,
    )
    assert s is not None
    parts = [s.market, s.sector, s.rates, s.usd, s.own]
    assert all(0.0 <= p <= 1.0 for p in parts)
    assert sum(parts) == pytest.approx(1.0, abs=1e-9)
    if not use_sector:
        assert s.sector == 0.0
    if not use_rates:
        assert s.rates == 0.0
    if not use_usd:
        assert s.usd == 0.0


def test_short_or_constant_series_returns_none():
    assert decompose([0.0] * 250, [0.01] * 250, None, None, None) is None
    assert decompose([0.01, -0.01] * 20, [0.01, 0.0] * 20, None, None, None) is None


def test_sector_gain_counted_after_market():
    rng = random.Random(11)
    n = 250
    m = [rng.gauss(0, 0.01) for _ in range(n)]
    sec = [rng.gauss(0, 0.01) for _ in range(n)]
    y = [m[i] + sec[i] + rng.gauss(0, 0.001) for i in range(n)]
    s = decompose(y, m, sec, None, None)
    assert s is not None
    assert s.sector > 0.2
    assert s.own < 0.1


def test_ols_r2_perfect_fit_and_intercept():
    x = _series(1, 100)
    y = [3.0 * v + 5.0 for v in x]
    assert ols_r2(y, [x]) == pytest.approx(1.0, abs=1e-9)


def test_ols_r2_singular_returns_none():
    x = _series(2, 100)
    assert ols_r2(_series(5, 100), [x, list(x)]) is None
    assert ols_r2(_series(5, 100), [[0.01] * 100]) is None


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_ols_r2_non_finite_returns_none(bad):
    x = _series(1, 100)
    y = _series(2, 100)
    y_bad = list(y)
    y_bad[10] = bad
    assert ols_r2(y_bad, [x]) is None
    x_bad = list(x)
    x_bad[50] = bad
    assert ols_r2(y, [x_bad]) is None


def test_ols_r2_length_mismatch_returns_none():
    assert ols_r2(_series(1, 100), [_series(2, 90)]) is None


def test_collinear_extra_factor_adds_nothing():
    m = _series(4)
    y = [m[i] + 0.002 * math.sin(i) for i in range(len(m))]
    s = decompose(y, m, list(m), None, None)
    assert s is not None
    assert s.sector == pytest.approx(0.0, abs=1e-9)
    assert sum([s.market, s.sector, s.rates, s.usd, s.own]) == pytest.approx(1.0)


def test_constants():
    assert FACTOR_PROXIES == {"market": "SPY", "rates": "^TNX", "usd": "UUP"}
    assert SECTOR_ETF["Information Technology"] == "XLK"
    assert isinstance(VarianceSplit(0.5, 0.1, 0.1, 0.1, 0.2), VarianceSplit)
