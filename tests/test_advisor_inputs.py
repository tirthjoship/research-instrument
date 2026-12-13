"""Advisor inputs: 2026-12 export parsing, cash/override YAML, holdings date, market cap."""

from __future__ import annotations

import dataclasses
import os
from datetime import date
from pathlib import Path

import pytest

from adapters.data.market_cap_provider import MarketCapProvider
from application.advisor_inputs import (
    CashBalance,
    holdings_date,
    load_cash,
    load_tier_overrides,
    newest_holdings_file,
)
from application.holdings_reader import (
    Holding,
    aggregate_holdings_by_ticker,
    read_holdings,
)
from domain.advisor import Tier

HEADER = (
    '"Account Name","Account Type","Account Classification","Account Number","Symbol",'
    '"Exchange","MIC","Name","Security Type","Quantity","Position Direction",'
    '"Market Price","Market Price Currency","Book Value (CAD)"'
)
ROWS = [
    '"A","TFSA","Trade","ACCT-SECRET-111","ZZUS","NYSE","XNYS","Zed US","EQUITY","10","LONG","5","USD","70"',
    '"A","RRSP","Trade","ACCT-SECRET-222","ZZCA","TSX","XTSE","Zed CA","EQUITY","4","LONG","9","CAD","30"',
    '"A","TFSA","Trade","ACCT-SECRET-111","ZZETF","BATS","BATS","Zed ETF","ETF","2","LONG","50","USD","120"',
]


def _csv(
    tmp_path: Path, footer: str | None = "As of 2026-11-30 11:28 GMT-07:00"
) -> str:
    lines = [HEADER, *ROWS]
    if footer:
        lines += ["", f'"{footer}"']
    p = tmp_path / "holdings-report-x.csv"
    p.write_text("\n".join(lines) + "\n")
    return str(p)


def test_reader_parses_currency_and_security_type(tmp_path: Path) -> None:
    hs = read_holdings(_csv(tmp_path))
    assert [(h.ticker, h.currency, h.security_type) for h in hs] == [
        ("ZZUS", "USD", "EQUITY"),
        ("ZZCA.TO", "CAD", "EQUITY"),
        ("ZZETF", "USD", "ETF"),
    ]


def test_account_number_never_on_holding(tmp_path: Path) -> None:
    hs = read_holdings(_csv(tmp_path))
    names = {f.name for f in dataclasses.fields(Holding)}
    assert not any("account_number" in n or n == "number" for n in names)
    for h in hs:
        assert "ACCT-SECRET" not in repr(h)


def test_holding_defaults_keep_old_callers_working() -> None:
    h = Holding("X", 1.0, 2.0, "TFSA")
    assert (h.currency, h.security_type) == ("CAD", "EQUITY")


def test_aggregate_carries_currency_and_type() -> None:
    hs = [
        Holding("ZZUS", 1, 1, "TFSA", "USD", "ETF"),
        Holding("ZZUS", 2, 2, "RRSP", "USD", "ETF"),
    ]
    (agg,) = aggregate_holdings_by_ticker(hs)
    assert (agg.currency, agg.security_type, agg.shares) == ("USD", "ETF", 3)


def test_holdings_date_reads_footer(tmp_path: Path) -> None:
    assert holdings_date(_csv(tmp_path), None) == date(2026, 11, 30)


def test_holdings_date_override_beats_footer(tmp_path: Path) -> None:
    assert holdings_date(_csv(tmp_path), "2026-12-01") == date(2026, 12, 1)


def test_holdings_date_falls_back_to_mtime(tmp_path: Path) -> None:
    p = _csv(tmp_path, footer=None)
    ts = date(2026, 10, 5)
    t = __import__("datetime").datetime(2026, 10, 5, 12).timestamp()
    os.utime(p, (t, t))
    assert holdings_date(p, None) == ts


def test_newest_holdings_file_by_as_of(tmp_path: Path) -> None:
    for name, d in (
        ("holdings-report-a.csv", "2026-10-01"),
        ("holdings-report-b.csv", "2026-12-01"),
    ):
        (tmp_path / name).write_text(f'{HEADER}\n\n"As of {d} 10:00 GMT"\n')
    assert newest_holdings_file(str(tmp_path)).endswith("holdings-report-b.csv")


def test_newest_holdings_file_fallback(tmp_path: Path) -> None:
    assert newest_holdings_file(str(tmp_path)).endswith("holdings.csv")


def test_load_cash(tmp_path: Path) -> None:
    p = tmp_path / "cash.yaml"
    p.write_text("TFSA: {USD: 120.5, CAD: 0}\nRRSP: {CAD: 10}\n")
    assert load_cash(str(p)) == [
        CashBalance("TFSA", "USD", 120.5),
        CashBalance("TFSA", "CAD", 0.0),
        CashBalance("RRSP", "CAD", 10.0),
    ]
    assert load_cash(str(tmp_path / "missing.yaml")) == []


def test_load_tier_overrides(tmp_path: Path) -> None:
    p = tmp_path / "t.yaml"
    p.write_text("AAA: core\nBBB: moonshot\n")
    assert load_tier_overrides(str(p)) == {"AAA": Tier.CORE, "BBB": Tier.MOONSHOT}
    assert load_tier_overrides(str(tmp_path / "missing.yaml")) == {}


def test_bad_tier_names_ticker(tmp_path: Path) -> None:
    p = tmp_path / "t.yaml"
    p.write_text("AAA: speculative\n")
    with pytest.raises(ValueError, match="AAA"):
        load_tier_overrides(str(p))


def test_market_cap_fetch_cache_and_none_not_cached(tmp_path: Path) -> None:
    calls: list[str] = []

    def fetch(t: str) -> float | None:
        calls.append(t)
        return None if t == "NOPE" else 5e9

    cache = str(tmp_path / "mc.json")
    mp = MarketCapProvider(cache, fetch)
    assert mp.market_cap_usd("AAA") == 5e9
    assert mp.market_cap_usd("AAA") == 5e9
    assert mp.market_cap_usd("NOPE") is None
    assert mp.market_cap_usd("NOPE") is None
    assert calls == ["AAA", "NOPE", "NOPE"]
    again = MarketCapProvider(cache, lambda t: pytest.fail("should be cached"))
    assert again.market_cap_usd("AAA") == 5e9


def test_load_export_cash_reads_currency_rows(tmp_path: Path) -> None:
    from application.advisor_inputs import CashBalance, load_export_cash

    p = tmp_path / "h.csv"
    p.write_text(
        "Account Type,Symbol,Exchange,Security Type,Quantity,Market Value,"
        "Market Value Currency\n"
        "TFSA,USD,,CURRENCY,919.3,919.3,USD\n"
        'RRSP,CAD,,CURRENCY,"1,050.5","1,050.5",CAD\n'
        "RRSP,USD,,CURRENCY,0,0,USD\n"
        "TFSA,AAPL,NASDAQ,EQUITY,2,400,USD\n"
        "\n"
        "As of 2026-12-13 11:28 GMT-07:00\n"
    )
    assert load_export_cash(str(p)) == [
        CashBalance("TFSA", "USD", 919.3),
        CashBalance("RRSP", "CAD", 1050.5),
    ]
    assert load_export_cash(str(tmp_path / "missing.csv")) == []


def test_merge_cash_override_replaces_same_account_and_currency() -> None:
    from application.advisor_inputs import CashBalance, merge_cash

    base = [CashBalance("TFSA", "USD", 900.0), CashBalance("RRSP", "CAD", 50.0)]
    override = [CashBalance("TFSA", "USD", 10.0), CashBalance("FHSA", "CAD", 5.0)]
    assert merge_cash(base, override) == [
        CashBalance("TFSA", "USD", 10.0),
        CashBalance("RRSP", "CAD", 50.0),
        CashBalance("FHSA", "CAD", 5.0),
    ]
