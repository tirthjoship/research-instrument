"""Tests for tiers, proceeds routing, glide queue and review alerts (ADR-069)."""

from __future__ import annotations

import pytest

from domain.advisor import (
    TIER_TARGETS,
    BookLine,
    Tier,
    classify_tier,
    glide_queue,
    moonshot_limits,
    review_alerts,
    route_proceeds,
    tier_weights,
)

AS_OF = "2026-12-14"


def _l(
    ticker: str,
    mv: float,
    tier: Tier = Tier.DYNAMIC,
    acct: str = "TFSA",
    verdict: str = "HOLD",
    rs: float | None = None,
    flags: tuple[str, ...] = (),
    sector: str = "Health Care",
) -> BookLine:
    return BookLine(
        ticker=ticker,
        account_type=acct,
        currency="USD",
        quantity=10.0,
        market_value_cad=mv,
        sector=sector,
        is_fund=False,
        tier=tier,
        relative_strength=rs,
        risk_verdict=verdict,
        behavior_flags=flags,
    )


# --- classify_tier ---------------------------------------------------------


def test_classify_override_beats_everything() -> None:
    assert classify_tier("VOO", True, None, {"VOO": Tier.MOONSHOT}) is Tier.MOONSHOT


def test_classify_core_etf() -> None:
    assert classify_tier("VOO", True, None, {}) is Tier.CORE
    assert classify_tier("VFV.TO", True, 1e9, {}) is Tier.CORE


def test_classify_other_fund_dynamic() -> None:
    assert classify_tier("QQQ", True, 1e9, {}) is Tier.DYNAMIC


def test_classify_small_cap_moonshot_and_boundary() -> None:
    assert classify_tier("X", False, 1.9e9, {}) is Tier.MOONSHOT
    assert classify_tier("X", False, 2e9, {}) is Tier.DYNAMIC
    assert classify_tier("X", False, None, {}) is Tier.DYNAMIC


# --- tier_weights ----------------------------------------------------------


def test_tier_weights_all_keys_include_cash() -> None:
    w = tier_weights([_l("A", 30, Tier.CORE), _l("B", 50)], 20)
    assert w == {Tier.CORE: 0.3, Tier.DYNAMIC: 0.5, Tier.MOONSHOT: 0.0}


def test_tier_weights_empty() -> None:
    assert tier_weights([], 0) == {t: 0.0 for t in Tier}


# --- route_proceeds --------------------------------------------------------


def _route(weights, currency="USD", acct="RRSP"):
    return route_proceeds(1000.0, currency, acct, weights, TIER_TARGETS, AS_OF, "src")


def test_route_largest_gap_core() -> None:
    it = _route({Tier.CORE: 0.1, Tier.DYNAMIC: 0.5, Tier.MOONSHOT: 0.2})
    assert it.ticker == "VOO" and it.kind == "route"
    assert it.explainer == "tier_route"
    assert it.key == f"{AS_OF}|route|src"
    assert it.amount_cad == 1000.0 and it.account_type == "RRSP"


def test_route_dynamic_has_no_ticker_and_names_tier() -> None:
    it = _route({Tier.CORE: 0.3, Tier.DYNAMIC: 0.2, Tier.MOONSHOT: 0.2})
    assert it.ticker is None and "dynamic" in it.reason.lower()


def test_route_moonshot_when_largest_gap() -> None:
    it = _route({Tier.CORE: 0.3, Tier.DYNAMIC: 0.5, Tier.MOONSHOT: 0.0})
    assert it.ticker is None and "moonshot" in it.reason.lower()


def test_route_tie_prefers_core_then_dynamic() -> None:
    zero = {t: 0.0 for t in Tier}
    t = {Tier.CORE: 0.2, Tier.DYNAMIC: 0.2, Tier.MOONSHOT: 0.2}
    it = route_proceeds(1.0, "USD", "RRSP", zero, t, AS_OF, "s")
    assert it.ticker == "VOO"
    t2 = {Tier.CORE: 0.0, Tier.DYNAMIC: 0.2, Tier.MOONSHOT: 0.2}
    it2 = route_proceeds(1.0, "USD", "RRSP", zero, t2, AS_OF, "s")
    assert it2.ticker is None and "dynamic" in it2.reason.lower()


def test_route_never_converts_currency() -> None:
    w = {Tier.CORE: 0.0, Tier.DYNAMIC: 0.5, Tier.MOONSHOT: 0.2}
    cad = _route(w, "CAD")
    usd = _route(w, "USD")
    assert cad.ticker == "VFV.TO" and cad.currency == "CAD"
    assert usd.ticker == "VOO" and usd.currency == "USD"


def test_route_usd_core_withholding_warning_in_tfsa_fhsa_only() -> None:
    w = {Tier.CORE: 0.0, Tier.DYNAMIC: 0.5, Tier.MOONSHOT: 0.2}
    for acct in ("TFSA", "FHSA"):
        assert "us_dividend_withholding_15pct" in _route(w, "USD", acct).warnings
    assert _route(w, "USD", "RRSP").warnings == ()
    assert _route(w, "CAD", "TFSA").warnings == ()


# --- moonshot_limits -------------------------------------------------------


def test_moonshot_name_over_cap_stop_adding() -> None:
    lines = [
        _l("M1", 2, Tier.MOONSHOT, "TFSA"),
        _l("M1", 2, Tier.MOONSHOT, "RRSP"),  # aggregated 4% > 3%
        _l("M2", 3, Tier.MOONSHOT),  # exactly 3% not over
        _l("D", 93),
    ]
    items = moonshot_limits(lines, 0.0, AS_OF)
    assert [i.ticker for i in items] == ["M1"]
    assert items[0].kind == "stop_adding"
    assert items[0].key == f"{AS_OF}|stop_adding|moonshot:M1|None"
    assert items[0].explainer == "moonshot_limit"


def test_moonshot_tier_at_max() -> None:
    lines = [_l(f"M{i}", 2, Tier.MOONSHOT) for i in range(10)] + [_l("D", 80)]
    items = moonshot_limits(lines, 0.0, AS_OF)
    tier = [i for i in items if i.ticker is None]
    assert len(tier) == 1 and tier[0].sector is None
    assert tier[0].key == f"{AS_OF}|stop_adding|moonshot_tier|None"
    assert "moonshot tier at max" in tier[0].reason
    assert tier[0].kind == "stop_adding"
    assert tier[0].explainer == "moonshot_limit"


def test_moonshot_none_when_within_limits() -> None:
    lines = [_l("M1", 3, Tier.MOONSHOT), _l("D", 97)]
    assert moonshot_limits(lines, 0.0, AS_OF) == []
    assert moonshot_limits([], 0.0, AS_OF) == []


# --- glide_queue -----------------------------------------------------------


def _glide(lines, cash=0.0, blocked=frozenset(), queued=False):
    return glide_queue(lines, cash, AS_OF, blocked, queued)


def test_glide_picks_two_weakest_none_last() -> None:
    lines = [
        _l("C", 10, Tier.CORE, verdict="TRIM", rs=-9.0),
        _l("A", 10, verdict="TRIM", rs=-0.5),
        _l("B", 10, verdict="REVIEW", rs=-0.2),
        _l("D", 10, verdict="TRIM", rs=-0.9),
        _l("E", 10, verdict="TRIM", rs=None),
        _l("H", 10, verdict="HOLD", rs=-5.0),
    ]
    items = _glide(lines)
    assert [i.ticker for i in items] == ["D", "A"]
    assert all(i.kind == "glide" and i.explainer == "glide" for i in items)


def test_glide_includes_reduce_verdict() -> None:
    lines = [_l("A", 10, verdict="REDUCE", rs=-0.5), _l("H", 10, verdict="HOLD")]
    assert [i.ticker for i in _glide(lines)] == ["A"]


def test_glide_none_sorts_last_then_ticker() -> None:
    lines = [
        _l("Z", 10, verdict="TRIM", rs=None),
        _l("Y", 10, verdict="REVIEW", rs=None),
        _l("X", 10, verdict="REVIEW", rs=0.1),
    ]
    assert [i.ticker for i in _glide(lines)] == ["X", "Y"]


def test_glide_aggregates_accounts_one_item_per_ticker() -> None:
    lines = [
        _l("A", 5, acct="TFSA", verdict="TRIM", rs=-1.0),
        _l("A", 5, acct="RRSP", verdict="TRIM", rs=-1.0),
        _l("B", 10, verdict="REVIEW", rs=-0.1),
    ]
    assert [i.ticker for i in _glide(lines)] == ["A", "B"]


def test_glide_empty_cases() -> None:
    weak = [_l("A", 10, verdict="TRIM", rs=-1.0)]
    assert _glide(weak, queued=True) == []
    core_full = [_l("VOO", 40, Tier.CORE)] + weak
    assert _glide(core_full) == []  # core 0.8 >= 0.30
    assert _glide(weak, blocked=frozenset({"A"})) == []
    assert _glide([]) == []


# --- review_alerts ---------------------------------------------------------


def test_review_alert_explainer_precedence() -> None:
    lines = [
        _l("W", 10, verdict="TRIM", flags=("disposition_risk", "winner_past_stop")),
        _l("D", 10, verdict="TRIM", flags=("disposition_risk",)),
        _l("T", 10, verdict="TRIM"),
        _l("X", 10, verdict="REDUCE"),
        _l("XD", 10, verdict="REDUCE", flags=("disposition_risk",)),
        _l("R", 10, verdict="REVIEW"),
    ]
    got = {i.ticker: i.explainer for i in review_alerts(lines, AS_OF, frozenset())}
    assert got == {
        "W": "winner_past_stop",
        "D": "disposition_risk",
        "T": "risk_trim",
        "X": "trend_break",
        "XD": "disposition_risk",
    }


def test_review_alert_one_per_ticker_and_blocked() -> None:
    lines = [
        _l("A", 5, acct="TFSA", verdict="TRIM"),
        _l("A", 5, acct="RRSP", verdict="TRIM"),
        _l("B", 5, verdict="TRIM"),
    ]
    items = review_alerts(lines, AS_OF, frozenset({"B"}))
    assert [i.ticker for i in items] == ["A"]
    assert items[0].kind == "review"
    assert items[0].key == f"{AS_OF}|review|A|None"


@pytest.mark.parametrize("fn", [lambda: review_alerts([], AS_OF, frozenset())])
def test_review_empty(fn) -> None:
    assert fn() == []


def test_glide_uses_given_core_target() -> None:
    lines = [_l("VOO", 20, Tier.CORE), _l("A", 80, verdict="TRIM", rs=-1.0)]
    assert [i.ticker for i in _glide(lines)] == ["A"]  # core 0.2 < default 0.30
    assert glide_queue(lines, 0.0, AS_OF, frozenset(), False, core_target=0.2) == []
    got = glide_queue(lines, 0.0, AS_OF, frozenset(), False, core_target=0.5)
    assert [i.ticker for i in got] == ["A"]


def test_route_withholding_case_insensitive_and_no_core_etf() -> None:
    w = {Tier.CORE: 0.0, Tier.DYNAMIC: 0.5, Tier.MOONSHOT: 0.2}
    assert "us_dividend_withholding_15pct" in _route(w, "USD", "tfsa").warnings
    # No core ETF for this currency: no route item rather than a crash.
    assert _route(w, "INR", "RRSP") is None
    # A non-core destination needs no ETF, so the item is still produced.
    it = _route({Tier.CORE: 0.3, Tier.DYNAMIC: 0.0, Tier.MOONSHOT: 0.2}, "INR")
    assert it is not None and it.ticker is None


def test_review_and_glide_reasons_use_plain_labels() -> None:
    lines = [
        _l("T", 10, verdict="TRIM"),
        _l("X", 10, verdict="REDUCE"),
    ]
    reasons = {i.ticker: i.reason for i in review_alerts(lines, AS_OF, frozenset())}
    assert "sell-side risk flag (TRIM)" in reasons["T"]
    assert "broken trend (REDUCE)" in reasons["X"]
    for r in reasons.values():
        assert "risk_trim" not in r and "trend_break" not in r
        assert "trim" not in r.replace("(TRIM)", "")
    glide = _glide([_l("G", 10, verdict="REDUCE", rs=-1.0)])
    assert "(REDUCE)" in glide[0].reason and "(REVIEW)" not in glide[0].reason
