"""Tests for domain/advisor.py concentration rules (ADR-069)."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from domain.advisor import (
    ACCOUNT_ORDER,
    BookLine,
    Tier,
    concentration_advice,
    sector_weights,
    ticker_weights,
)

AS_OF = "2026-12-14"


def _line(
    ticker: str,
    acct: str,
    mv: float,
    sector: str = "Information Technology",
    qty: float = 10.0,
    currency: str = "USD",
    is_fund: bool = False,
) -> BookLine:
    return BookLine(
        ticker=ticker,
        account_type=acct,
        currency=currency,
        quantity=qty,
        market_value_cad=mv,
        sector=sector,
        is_fund=is_fund,
        tier=Tier.DYNAMIC,
        relative_strength=None,
        risk_verdict="HOLD",
    )


def _filler(mv: float, n: int = 1) -> list[BookLine]:
    return [_line(f"F{i}", "TFSA", mv / n, sector=f"S{i}") for i in range(n)]


def _advise(lines, cash=0.0, blocked=frozenset(), fractional=True):
    return concentration_advice(lines, cash, AS_OF, blocked, fractional)


def test_weights_include_cash() -> None:
    lines = [_line("A", "TFSA", 80), _line("B", "TFSA", 20)]
    assert ticker_weights(lines, 100) == {"A": 0.4, "B": 0.1}


def test_stop_adding_at_soft_limit() -> None:
    lines = [_line("A", "TFSA", 10)] + _filler(90, 9)
    items = _advise(lines)
    stops = [i for i in items if i.kind == "stop_adding" and i.ticker == "A"]
    assert len(stops) == 1 and stops[0].explainer == "concentration"
    assert not [i for i in items if i.kind == "trim"]


def test_trim_third_of_excess() -> None:
    lines = [_line("A", "RRSP", 30, qty=30)] + _filler(70, 7)
    trims = [i for i in _advise(lines) if i.kind == "trim"]
    assert len(trims) == 1
    assert trims[0].amount_cad == pytest.approx((0.30 - 0.20) * 100 / 3)
    assert trims[0].shares == pytest.approx(3.3333, abs=1e-4)
    assert trims[0].account_type == "RRSP"


def test_trim_splits_across_accounts() -> None:
    lines = [
        _line("A", "RRSP", 10, qty=1),
        _line("A", "TFSA", 200, qty=20),
    ] + _filler(390, 13)
    trims = [i for i in _advise(lines) if i.kind == "trim"]
    assert [t.account_type for t in trims] == ["RRSP", "TFSA"]
    assert trims[0].shares == 1.0
    assert sum(t.amount_cad or 0 for t in trims) == pytest.approx(
        (210 / 600 - 0.2) * 600 / 3
    )
    assert trims[1].shares is not None and trims[1].shares <= 20


def test_trim_account_order_non_registered_last_and_warned() -> None:
    lines = [_line("A", "Non-registered", 30, qty=30)] + _filler(70, 7)
    trims = [i for i in _advise(lines) if i.kind == "trim"]
    assert trims[0].warnings == ("superficial_loss_check",)


def test_blocked_ticker_not_trimmed() -> None:
    lines = [_line("A", "RRSP", 30, qty=30)] + _filler(70, 7)
    items = _advise(lines, blocked=frozenset({"A"}))
    assert not [i for i in items if i.kind == "trim"]
    assert [i for i in items if i.kind == "stop_adding" and i.ticker == "A"]


def test_sector_soft_and_hard() -> None:
    it = [_line(f"T{i}", "TFSA", 5, qty=5) for i in range(8)]  # 0.40
    lines = it + _filler(60, 6)
    items = _advise(lines)
    sec_stops = [i for i in items if i.kind == "stop_adding" and i.sector]
    assert len(sec_stops) == 1
    assert sec_stops[0].sector == "Information Technology"
    assert sec_stops[0].explainer == "sector_concentration"
    trims = [i for i in items if i.kind == "trim"]
    assert sum(t.amount_cad or 0 for t in trims) == pytest.approx(
        (0.40 - 0.35) * 100 / 3
    )
    assert trims[0].ticker == "T0"  # ties broken by ticker, largest first


def test_sector_trim_largest_first() -> None:
    lines = [
        _line("SMALL", "TFSA", 5, qty=5),
        _line("MID", "TFSA", 8, qty=8),
        _line("ZBIG", "TFSA", 10, qty=10),
        _line("BIG2", "TFSA", 9, qty=9),
        _line("BIG3", "TFSA", 9, qty=9),
    ] + _filler(59, 6)
    trims = [i for i in _advise(lines) if i.kind == "trim"]
    assert trims and trims[0].ticker == "ZBIG"


def test_sector_trim_spills_to_next_name() -> None:
    # 25 names x 2 = 0.50 sector weight; trim need 5 exceeds the largest name (2).
    lines = [_line(f"T{i:02d}", "TFSA", 2, qty=2) for i in range(25)] + _filler(50, 5)
    trims = [i for i in _advise(lines) if i.kind == "trim"]
    assert [(t.ticker, t.amount_cad) for t in trims] == [
        ("T00", pytest.approx(2.0)),
        ("T01", pytest.approx(2.0)),
        ("T02", pytest.approx(1.0)),
    ]
    assert sum(t.amount_cad or 0 for t in trims) == pytest.approx(
        (0.50 - 0.35) * 100 / 3
    )


def test_blocked_ticker_never_sector_trim_source() -> None:
    it = [_line(f"T{i}", "TFSA", 5, qty=5) for i in range(8)]
    lines = it + _filler(60, 6)
    trims = [i for i in _advise(lines, blocked=frozenset({"T0"})) if i.kind == "trim"]
    assert trims and all(t.ticker != "T0" for t in trims)
    assert trims[0].ticker == "T1"


def test_exactly_hard_limit_no_trim_and_empty_book() -> None:
    lines = [_line("A", "RRSP", 20, qty=20)] + _filler(80, 8)
    assert not [i for i in _advise(lines) if i.kind == "trim"]
    assert _advise([]) == []
    assert _advise([_line("Z", "TFSA", 0.0, qty=0.0)]) == []


def test_sector_trim_skips_already_trimmed() -> None:
    lines = [
        _line("A", "TFSA", 25, qty=25),
        _line("B", "TFSA", 15, qty=15),
    ] + _filler(60, 6)
    trims = [i for i in _advise(lines) if i.kind == "trim"]
    a = [t for t in trims if t.ticker == "A"]
    b = [t for t in trims if t.ticker == "B"]
    assert len(a) == 1 and a[0].explainer == "concentration"
    assert a[0].amount_cad == pytest.approx(0.05 * 100 / 3)
    after = 0.40 - 0.05 / 3
    assert len(b) == 1 and b[0].explainer == "sector_concentration"
    assert b[0].amount_cad == pytest.approx((after - 0.35) * 100 / 3)


def test_funds_and_unknown_excluded_from_sector_limits() -> None:
    lines = [
        _line("VOO", "TFSA", 50, sector="Unknown", is_fund=True),
        _line("U1", "TFSA", 25, sector="Unknown"),
        _line("U2", "TFSA", 25, sector="Unknown"),
    ]
    assert "Unknown" not in sector_weights([lines[0]], 0)
    items = _advise(lines)
    assert not [i for i in items if i.sector]
    assert not [i for i in items if i.ticker == "VOO"]


def test_whole_shares_floor() -> None:
    lines = [_line("A", "RRSP", 30, qty=30)] + _filler(70, 7)
    trims = [i for i in _advise(lines, fractional=False) if i.kind == "trim"]
    assert trims[0].shares == 3.0
    tiny = [_line("A", "RRSP", 30, qty=3)] + _filler(
        70, 7
    )  # 10/share, needs 0.33 share
    assert not [i for i in _advise(tiny, fractional=False) if i.kind == "trim"]


def test_keys_deterministic() -> None:
    lines = [_line("A", "RRSP", 30, qty=30)] + _filler(70, 7)
    first, second = _advise(lines), _advise(lines)
    assert [i.key for i in first] == [i.key for i in second]
    trim = next(i for i in first if i.kind == "trim")
    assert trim.key == f"{AS_OF}|trim|A|RRSP"
    stop = next(i for i in first if i.kind == "stop_adding" and i.ticker == "A")
    assert stop.key == f"{AS_OF}|stop_adding|A|None"
    assert trim.to_row()["rules_version"] == "advisor-v1"


@given(
    st.lists(
        st.tuples(
            st.sampled_from(["A", "B", "C", "D"]),
            st.sampled_from(list(ACCOUNT_ORDER)),
            st.floats(min_value=1.0, max_value=1000.0),
            st.floats(min_value=0.5, max_value=100.0),
            st.sampled_from(["Information Technology", "Health Care"]),
        ),
        min_size=1,
        max_size=12,
    ),
    st.floats(min_value=0.0, max_value=500.0),
    st.booleans(),
)
def test_trim_never_exceeds_holdings(rows, cash, fractional) -> None:
    sector_of = {"A": rows[0][4]}
    lines = [
        _line(t, a, mv, sector=sector_of.setdefault(t, s), qty=q)
        for t, a, mv, q, s in rows
    ]
    held: dict[tuple[str, str], float] = {}
    for ln in lines:
        held[(ln.ticker, ln.account_type)] = (
            held.get((ln.ticker, ln.account_type), 0.0) + ln.quantity
        )
    used: dict[tuple[str, str], float] = {}
    for it in _advise(lines, cash, fractional=fractional):
        if it.kind == "trim":
            k = (str(it.ticker), str(it.account_type))
            used[k] = used.get(k, 0.0) + float(it.shares or 0)
    for k, v in used.items():
        assert v <= held[k] + 1e-9


def test_sector_excess_net_of_pending_open_trims() -> None:
    # Same book as test_sector_trim_skips_already_trimmed, but A was trimmed
    # earlier this month (blocked, not yet executed): its open trim amount comes
    # off the sector weight exactly as a same-run stock trim would.
    lines = [
        _line("A", "TFSA", 25, qty=25),
        _line("B", "TFSA", 15, qty=15),
    ] + _filler(60, 6)
    pending = {"A": 0.05 * 100 / 3}
    items = concentration_advice(lines, 0.0, AS_OF, frozenset({"A"}), True, pending)
    trims = [i for i in items if i.kind == "trim"]
    assert [t.ticker for t in trims] == ["B"]
    after = 0.40 - 0.05 / 3
    assert trims[0].amount_cad == pytest.approx((after - 0.35) * 100 / 3)
    # Without the pending amount the sector trim would be larger.
    plain = concentration_advice(lines, 0.0, AS_OF, frozenset({"A"}), True)
    b = [i for i in plain if i.kind == "trim"]
    assert b[0].amount_cad == pytest.approx((0.40 - 0.35) * 100 / 3)


# --- account labels: case-insensitive order, taxable warning -----------------


def test_account_rank_case_insensitive_unknown_last() -> None:
    from domain.advisor import account_rank

    assert account_rank("rrsp") == account_rank("RRSP") == 0
    assert account_rank("Tfsa") == 1
    assert account_rank("fhsa") == 2
    assert account_rank("NON-REGISTERED") == 3
    assert account_rank("Margin") == account_rank("Cash") == 4


def test_superficial_loss_warning_on_any_taxable_account() -> None:
    lines = [
        _line("A", "Margin", 20, qty=20),
        _line("A", "tfsa", 20, qty=20),
        _line("A", "Non-Registered", 20, qty=20),
    ] + _filler(40, 4)
    # A is 60%: trim (0.60 - 0.20) * 100 / 3 = 13.33 -> all from tfsa first.
    trims = [i for i in _advise(lines) if i.kind == "trim"]
    assert [t.account_type for t in trims] == ["tfsa"]
    assert trims[0].warnings == ()

    big = [
        _line("B", "Margin", 30, qty=30),
        _line("B", "non-registered", 30, qty=30),
    ] + _filler(10, 1)
    # B is 6/7 of the book: trim spans non-registered first, then Margin.
    trims = [i for i in _advise(big) if i.kind == "trim"]
    assert [t.account_type for t in trims] == ["non-registered"]
    assert trims[0].warnings == ("superficial_loss_check",)
    only_margin = [_line("C", "Margin", 90, qty=90)] + _filler(10, 1)
    t = [i for i in _advise(only_margin) if i.kind == "trim"]
    assert t and t[0].account_type == "Margin"
    assert t[0].warnings == ("superficial_loss_check",)


def test_sector_trimmed_this_month_gets_stop_adding_but_no_new_trim() -> None:
    """One third of the excess per month: a sector already trimmed this month
    gets no second trim, however far it still sits over the limit."""
    it = [_line(f"T{i}", "TFSA", 5, qty=5) for i in range(8)]  # 0.40
    lines = it + _filler(60, 6)
    items = concentration_advice(
        lines,
        0.0,
        AS_OF,
        frozenset(),
        True,
        blocked_sectors=frozenset({"Information Technology"}),
    )
    assert not [i for i in items if i.kind == "trim"]
    assert [i.sector for i in items if i.kind == "stop_adding" and i.sector] == [
        "Information Technology"
    ]
