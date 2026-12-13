"""Tests for domain/advisor_review.py quarterly tier review and scoring."""

from __future__ import annotations

from datetime import date

import pytest
from hypothesis import given
from hypothesis import strategies as st

from domain.advisor import MOONSHOT_MAX, TIER_TARGETS, Tier
from domain.advisor_review import (
    HORIZONS,
    MIN_QUARTERS_TO_REGAIN,
    REVIEW_STEP,
    SWAP_COST,
    decision_excess,
    quarter_key,
    quarter_start,
    review_tiers,
)

START = dict(TIER_TARGETS)
POS = [0.02, 0.03, 0.025, 0.02, 0.03, 0.022, 0.028, 0.026]
NEG = [-0.02, -0.03, -0.01, -0.02]


def _review(
    dyn: list[float] | None = None,
    moon: list[float] | None = None,
    qd: int = 0,
    qm: int = 0,
    current: dict[Tier, float] | None = None,
) -> dict[Tier, float]:
    return review_tiers(
        {Tier.DYNAMIC: dyn or [], Tier.MOONSHOT: moon or []},
        {Tier.DYNAMIC: qd, Tier.MOONSHOT: qm},
        current if current is not None else dict(START),
    )


def test_constants() -> None:
    assert SWAP_COST == 0.0020
    assert HORIZONS == (21, 63)
    assert REVIEW_STEP == 0.10
    assert MIN_QUARTERS_TO_REGAIN == 2


def test_trailing_tier_loses_step_to_core() -> None:
    out = _review(dyn=NEG, qd=1)
    assert out[Tier.DYNAMIC] == pytest.approx(0.40)
    assert out[Tier.CORE] == pytest.approx(0.40)
    assert out[Tier.MOONSHOT] == pytest.approx(0.20)


def test_loss_bounded_by_current_share() -> None:
    cur = {Tier.CORE: 0.95, Tier.DYNAMIC: 0.05, Tier.MOONSHOT: 0.0}
    out = _review(dyn=NEG, qd=1, current=cur)
    assert out[Tier.DYNAMIC] == pytest.approx(0.0)
    assert out[Tier.CORE] == pytest.approx(1.0)


def test_one_quarter_positive_ci_does_not_regain() -> None:
    cur = {Tier.CORE: 0.40, Tier.DYNAMIC: 0.40, Tier.MOONSHOT: 0.20}
    out = _review(dyn=POS, qd=1, current=cur)
    assert out == pytest.approx(cur)


def test_two_quarters_positive_ci_regains_toward_start() -> None:
    cur = {Tier.CORE: 0.40, Tier.DYNAMIC: 0.40, Tier.MOONSHOT: 0.20}
    out = _review(dyn=POS, qd=2, current=cur)
    assert out[Tier.DYNAMIC] == pytest.approx(0.50)
    assert out[Tier.CORE] == pytest.approx(0.30)


def test_regain_never_exceeds_start() -> None:
    cur = {Tier.CORE: 0.35, Tier.DYNAMIC: 0.45, Tier.MOONSHOT: 0.20}
    out = _review(dyn=POS, qd=3, current=cur)
    assert out[Tier.DYNAMIC] == pytest.approx(0.50)
    assert out[Tier.CORE] == pytest.approx(0.30)


def test_core_never_below_target_from_regains() -> None:
    cur = {Tier.CORE: 0.30, Tier.DYNAMIC: 0.45, Tier.MOONSHOT: 0.25}
    out = _review(dyn=POS, qd=2, current=cur)
    assert out[Tier.CORE] >= TIER_TARGETS[Tier.CORE] - 1e-12
    assert out[Tier.DYNAMIC] == pytest.approx(0.45)


def test_moonshot_never_above_max() -> None:
    cur = {Tier.CORE: 0.45, Tier.DYNAMIC: 0.40, Tier.MOONSHOT: 0.15}
    out = _review(moon=POS, qm=2, current=cur)
    assert out[Tier.MOONSHOT] <= MOONSHOT_MAX + 1e-12
    assert out[Tier.MOONSHOT] == pytest.approx(0.20)


def test_empty_series_no_change() -> None:
    cur = {Tier.CORE: 0.40, Tier.DYNAMIC: 0.40, Tier.MOONSHOT: 0.20}
    assert _review(current=cur) == pytest.approx(cur)


def test_ci_not_positive_no_regain() -> None:
    mixed = [0.05, -0.04, 0.03, -0.03, 0.04, -0.02]
    cur = {Tier.CORE: 0.40, Tier.DYNAMIC: 0.40, Tier.MOONSHOT: 0.20}
    out = _review(dyn=mixed, qd=4, current=cur)
    assert out == pytest.approx(cur)


def test_sums_to_one() -> None:
    out = _review(dyn=NEG, moon=NEG, qd=1, qm=1)
    assert sum(out.values()) == pytest.approx(1.0, abs=1e-9)


series = st.lists(st.floats(-0.2, 0.2, allow_nan=False), max_size=12)


@given(
    dyn=series,
    moon=series,
    qd=st.integers(0, 6),
    qm=st.integers(0, 6),
    c=st.floats(0.30, 0.70),
    d=st.floats(0.0, 1.0),
)
def test_sum_invariant(
    dyn: list[float], moon: list[float], qd: int, qm: int, c: float, d: float
) -> None:
    dyn_w = d * (1 - c)
    cur = {Tier.CORE: c, Tier.DYNAMIC: dyn_w, Tier.MOONSHOT: 1 - c - dyn_w}
    out = _review(dyn=dyn, moon=moon, qd=qd, qm=qm, current=cur)
    assert sum(out.values()) == pytest.approx(1.0, abs=1e-9)
    assert all(v >= -1e-12 for v in out.values())


def test_decision_excess_sold() -> None:
    assert decision_excess(True, stock_ret=0.05, voo_ret=0.08) == pytest.approx(
        0.08 - 0.05 - 0.0020
    )


def test_decision_excess_kept() -> None:
    assert decision_excess(False, stock_ret=0.05, voo_ret=0.08) == pytest.approx(-0.03)


def test_quarter_key_and_start() -> None:
    assert quarter_key(date(2027, 3, 31)) == "2027Q1"
    assert quarter_key(date(2027, 4, 1)) == "2027Q2"
    assert quarter_key(date(2027, 12, 31)) == "2027Q4"
    assert quarter_start(date(2027, 5, 2)) == date(2027, 4, 1)
    assert quarter_start(date(2027, 1, 1)) == date(2027, 1, 1)
