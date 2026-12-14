# tests/test_portfolio_view.py
from adapters.visualization.portfolio_view import (
    PortfolioRow,
    enrich_holdings,
    top5_weight,
)
from domain.models import Holding


def _h(sym, qty, cost):
    return Holding(
        symbol=sym, quantity=qty, purchase_price=cost, purchase_date="2026-01-02"
    )


def test_enrich_computes_value_pnl_weight():
    holdings = [_h("AAA", 10, 100.0), _h("BBB", 5, 200.0)]
    prices = {
        "AAA": {"price": 110.0, "change_pct": 1.0},
        "BBB": {"price": 180.0, "change_pct": -2.0},
    }
    infos = {
        "AAA": {"sector": "Tech", "beta": 1.2, "dividendYield": 0.5},
        "BBB": {"sector": "Energy", "beta": 0.8, "dividendYield": 0.0},
    }
    brief = {
        "AAA": {"verdict": "HOLD", "why": "ok", "trend_state": "uptrend"},
        "BBB": {"verdict": "TRIM", "why": "weak", "trend_state": "broken"},
    }
    rows = enrich_holdings(holdings, prices, infos, brief)
    aaa = next(r for r in rows if r.ticker == "AAA")
    assert aaa.value == 1100.0
    assert aaa.cost == 1000.0
    assert round(aaa.pnl, 1) == 10.0
    assert aaa.today == 1.0
    assert aaa.sector == "Tech"
    assert aaa.verdict == "HOLD"
    # weights sum to ~100
    assert abs(sum(r.weight for r in rows) - 100.0) < 0.01


def test_missing_sector_is_unknown():
    rows = enrich_holdings(
        [_h("ZZZ", 1, 10.0)],
        {"ZZZ": {"price": 10.0, "change_pct": 0.0}},
        {"ZZZ": {}},
        {},
    )
    assert rows[0].sector == "Unknown"
    assert rows[0].verdict == ""  # DATA-GAP: not in brief


def test_zero_dividend_yield_is_none_gap():
    rows = enrich_holdings(
        [_h("ZZZ", 1, 10.0)],
        {"ZZZ": {"price": 10.0, "change_pct": 0.0}},
        {"ZZZ": {"dividendYield": 0.0}},
        {},
    )
    assert rows[0].dividend_yield is None  # DATA-GAP rendered as "—"


def test_top5_weight():
    rows = [
        PortfolioRow("T%d" % i, "Tech", float(w), 0, 0, 0, 0, "HOLD", "", None, 1.0, 0)
        for i, w in enumerate([30, 25, 20, 10, 8, 4, 3])
    ]
    assert abs(top5_weight(rows) - (30 + 25 + 20 + 10 + 8)) < 0.01


def test_usd_holding_value_converted_to_cad_before_pnl_and_weight():
    # Book value is CAD (broker "Book Value (CAD)"); price is USD.
    holdings = [_h("MU", 10, 138.0), _h("XIU.TO", 10, 30.0)]
    prices = {
        "MU": {"price": 200.0, "change_pct": 0.0},
        "XIU.TO": {"price": 33.0, "change_pct": 0.0},
    }
    rows = enrich_holdings(holdings, prices, {}, {}, fx_to_cad={"USD": 1.38})
    mu = next(r for r in rows if r.ticker == "MU")
    xiu = next(r for r in rows if r.ticker == "XIU.TO")
    assert round(mu.value, 2) == 2760.0  # 10 × 200 USD × 1.38
    assert round(mu.pnl, 1) == 100.0  # 2760 / 1380 − 1
    assert mu.in_cad is True
    assert xiu.value == 330.0 and round(xiu.pnl, 1) == 10.0
    assert round(mu.weight, 2) == round(2760 / 3090 * 100, 2)


def test_usd_holding_without_fx_is_flagged_not_silently_mixed():
    rows = enrich_holdings(
        [_h("MU", 10, 138.0)], {"MU": {"price": 200.0}}, {}, {}, fx_to_cad={}
    )
    assert rows[0].in_cad is False


def test_missing_price_falls_back_to_cad_cost_without_fx():
    rows = enrich_holdings([_h("MU", 10, 138.0)], {}, {}, {}, fx_to_cad={"USD": 1.38})
    assert rows[0].value == 1380.0 and rows[0].pnl == 0.0 and rows[0].in_cad


def test_positions_fx_rate_read_from_fetched_prices():
    from adapters.visualization.tabs.positions import FX_TICKER, _fx_to_cad

    assert _fx_to_cad({FX_TICKER: {"price": 1.38}}) == {"USD": 1.38}
    assert _fx_to_cad({}) == {}
