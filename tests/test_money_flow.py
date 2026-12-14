from datetime import date

import pytest

from domain.money_flow import (
    FlowFacts,
    accumulation_ratio,
    earnings_this_week,
    flow_deteriorating,
    relative_accumulation,
    revisions_down,
)

D = date(2026, 12, 13)


def facts(**kw: object) -> FlowFacts:
    base: dict[str, object] = {"ticker": "AAA", "facts_as_of": D}
    base.update(kw)
    return FlowFacts(**base)  # type: ignore[arg-type]


def test_accumulation_ratio_hand_built() -> None:
    closes = [10.0, 11.0, 10.5, 10.5, 12.0, 11.0]
    volumes = [100.0, 200.0, 50.0, 70.0, 300.0, 100.0]
    # returns: up(200), down(50), flat(70, ignored), up(300), down(100)
    assert accumulation_ratio(closes, volumes, lookback=5) == pytest.approx(500 / 150)


def test_accumulation_ratio_lookback_uses_last_returns() -> None:
    closes = [10.0, 9.0, 10.0, 11.0, 10.0]
    volumes = [1.0, 100.0, 10.0, 20.0, 5.0]
    # last 2 returns: up(20), down(5)
    assert accumulation_ratio(closes, volumes, lookback=2) == pytest.approx(4.0)


def test_accumulation_ratio_none_cases() -> None:
    assert accumulation_ratio([1.0, 2.0], [1.0, 1.0], lookback=5) is None
    assert accumulation_ratio([1.0, 2.0, 3.0], [1.0, 1.0, 1.0], lookback=2) is None
    assert accumulation_ratio([1.0, 2.0, 3.0], [1.0, 1.0]) is None
    assert accumulation_ratio([1.0, float("nan"), 0.5], [1.0, 1.0, 1.0], 2) is None
    assert accumulation_ratio([1.0, 0.5], [1.0, float("inf")], 1) is None


def test_relative_accumulation() -> None:
    assert relative_accumulation(1.2, 1.5) == pytest.approx(0.8)
    assert relative_accumulation(None, 1.5) is None
    assert relative_accumulation(1.2, None) is None
    assert relative_accumulation(1.2, 0.0) is None


def test_flow_all_none_is_none() -> None:
    assert flow_deteriorating(facts(), None) is None


def test_flow_clean_is_false() -> None:
    assert flow_deteriorating(facts(inst_top_holders_change_pct=1.0), None) is False
    assert flow_deteriorating(facts(), 1.0) is False


def test_inst_edge() -> None:
    assert flow_deteriorating(facts(inst_top_holders_change_pct=-2.0), None) is False
    assert flow_deteriorating(facts(inst_top_holders_change_pct=-2.01), None) is True


def test_short_edges() -> None:
    fire = facts(short_change_pct=0.16, short_pct_float=0.03)
    assert flow_deteriorating(fire, None) is True
    at_change = facts(short_change_pct=0.15, short_pct_float=0.05)
    assert flow_deteriorating(at_change, None) is False
    low_float = facts(short_change_pct=0.30, short_pct_float=0.0299)
    assert flow_deteriorating(low_float, None) is False
    # short change known but float unknown: cannot fire, but input is known
    assert flow_deteriorating(facts(short_change_pct=0.5), None) is False


def test_rel_acc_edge() -> None:
    assert flow_deteriorating(facts(), 0.85) is False
    assert flow_deteriorating(facts(), 0.849) is True


def test_revisions_edge() -> None:
    assert revisions_down(facts(eps_revision_30d_pct=-1.0)) is False
    assert revisions_down(facts(eps_revision_30d_pct=-1.01)) is True
    assert revisions_down(facts()) is None


def test_earnings_this_week() -> None:
    assert earnings_this_week(facts(next_earnings=date(2026, 12, 20)), D) is True
    assert earnings_this_week(facts(next_earnings=date(2026, 12, 21)), D) is False
    assert earnings_this_week(facts(next_earnings=date(2026, 12, 6)), D) is True
    assert earnings_this_week(facts(next_earnings=date(2026, 12, 5)), D) is False
    assert earnings_this_week(facts(), D) is None
