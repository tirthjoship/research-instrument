# tests/test_portfolio_review.py
from adapters.visualization.components.portfolio_review import (
    build_home_pointer_html,
    build_review_card_html,
)
from adapters.visualization.portfolio_view import PortfolioRow


def _row(tk, v, pnl):
    return PortfolioRow(
        tk, "Tech", 5.0, 100, 100, pnl, -0.5, v, "trend broke", None, 1.1, 10
    )


def test_review_card_has_ticker_and_pill():
    html = build_review_card_html(_row("PLTR", "REDUCE", -18.4))
    assert "PLTR" in html
    assert "REDUCE" in html
    assert "-18.4%" in html
    assert "trend broke" in html


def test_card_border_class_by_verdict():
    assert "reduce" in build_review_card_html(_row("A", "REDUCE", -5))
    assert "trim" in build_review_card_html(_row("B", "TRIM", -2))
    assert "review" in build_review_card_html(_row("C", "REVIEW", 1))


def test_pointer_defers_to_home():
    html = build_home_pointer_html()
    assert "Actions and research for this week are on Home." in html
    assert "Nothing needs review" not in html
    assert "discipline rule" not in html


def test_review_card_outer_tag_is_div_no_anchor():
    """The card must open with a <div> wrapper (CommonMark HTML-block rule 6
    only recognizes block-level tags for raw-HTML passthrough; <a> isn't one).
    It must also contain zero anchors — the card used to be wrapped in an
    <a href="?inspect=..."> for click-to-inspect, but a real browser
    navigation from that link wiped session state on Streamlit Cloud (see
    portfolio_detail.py). positions.py now renders a real st.button next to
    the card instead."""
    html = build_review_card_html(_row("PLTR", "REDUCE", -18.4))
    assert html.startswith('<div class="pf-review reduce">')
    assert "<a " not in html
    assert "href=" not in html
