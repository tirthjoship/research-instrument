"""Stake ranking for the weekly review (ADR-070)."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from domain.stake import (
    STAKE_RULES_VERSION,
    HoldingSignals,
    rank_look_into,
    signal_strength,
    stake,
)


def _quiet(ticker: str, weight: float) -> HoldingSignals:
    return HoldingSignals(ticker, weight, None, None, None, None, None, False)


def test_rules_version():
    assert STAKE_RULES_VERSION == "research-v1"


def test_strength_counts_each_signal_and_none_as_zero():
    s = HoldingSignals("A", 0.10, True, None, True, True, None, False)
    assert signal_strength(s) == 1.0 + 1.0 + 1.0 + 0.5


def test_strength_all_signals():
    s = HoldingSignals("A", 0.10, True, True, True, True, True, True)
    assert signal_strength(s) == 6.0


def test_stake_is_weight_times_strength():
    s = HoldingSignals("A", 0.20, None, None, None, None, None, True)
    assert stake(s) == pytest.approx(0.40)


def test_rank_top_n_ties_by_weight_then_ticker():
    sig = [_quiet("B", 0.1), _quiet("A", 0.1), _quiet("C", 0.3), _quiet("D", 0.0)]
    assert [t for t, _ in rank_look_into(sig, n=3)] == ["C", "A", "B"]


def test_equal_stake_breaks_by_weight_descending():
    # 0.2 * 1.0 == 0.1 * 2.0 (exactly representable)
    a = HoldingSignals("A", 0.1, True, None, None, None, None, False)
    b = _quiet("B", 0.2)
    assert [t for t, _ in rank_look_into([a, b])] == ["B", "A"]


def test_zero_and_negative_weights_excluded():
    sig = [_quiet("A", 0.0), _quiet("B", -0.1), _quiet("C", 0.1)]
    assert [t for t, _ in rank_look_into(sig)] == ["C"]


def test_large_quiet_position_can_outrank_small_noisy_one():
    big = HoldingSignals("MU", 0.165, False, False, False, False, False, True)
    small = HoldingSignals("X", 0.01, True, True, True, True, True, False)
    assert rank_look_into([small, big], n=1)[0][0] == "MU"


_opt = st.one_of(st.none(), st.booleans())
_signals = st.builds(
    HoldingSignals,
    ticker=st.text(alphabet="ABCDEFGH", min_size=1, max_size=3),
    weight=st.floats(min_value=0.0, max_value=1.0),
    below_trend=_opt,
    disposition=_opt,
    flow_deteriorating=_opt,
    revisions_down=_opt,
    earnings_this_week=_opt,
    near_limit=st.booleans(),
)


@given(st.lists(_signals, max_size=15), st.integers(min_value=0, max_value=8))
def test_rank_length_and_monotone(signals, n):
    out = rank_look_into(signals, n=n)
    assert len(out) == min(n, sum(1 for s in signals if s.weight > 0))
    stakes = [v for _, v in out]
    assert all(a >= b for a, b in zip(stakes, stakes[1:]))
