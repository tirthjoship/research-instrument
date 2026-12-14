"""Tests for build_treemap_html — squarified treemap HTML builder."""

from adapters.visualization.components.treemap import build_treemap_html
from adapters.visualization.portfolio_view import PortfolioRow


def _row(tk: str, sec: str, w: float, pnl: float, today: float, v: str) -> PortfolioRow:
    return PortfolioRow(tk, sec, w, 100, 100, pnl, today, v, "", None, 1.0, 1)


def _rows() -> list[PortfolioRow]:
    return [
        _row("NVDA", "Tech", 40.0, 75.0, 2.0, "HOLD"),
        _row("AAPL", "Tech", 25.0, -3.0, -0.5, "TRIM"),
        _row("XOM", "Energy", 20.0, 6.0, 1.0, "HOLD"),
        _row("ZZZ", "Unknown", 15.0, -2.0, -0.3, "HOLD"),
    ]


def test_grouped_renders_sectors_and_tiles() -> None:
    html = build_treemap_html(_rows(), lens="pnl", width=960.0, height=360.0)
    assert "Technology" in html or "Tech" in html
    assert 'class="pf-tile"' in html
    assert "Unknown" in html  # unknown sector block present


def test_small_book_is_flat() -> None:
    html = build_treemap_html(
        _rows()[:3], lens="pnl", width=960.0, height=360.0, flat=True
    )
    # flat mode: no sector header text, tiles still present
    assert 'class="pf-tile"' in html


def test_tiles_are_display_only_no_navigation() -> None:
    """Regression: tiles used to be <a href="?inspect=..."> anchors — a real
    browser-navigation click on Streamlit Cloud wiped session state (see
    portfolio_detail.py module docstring). Tiles must never contain a link."""
    html = build_treemap_html(_rows(), lens="pnl", width=960.0, height=360.0)
    assert "<a " not in html
    assert "href=" not in html


def test_hover_tip_has_exact_numbers() -> None:
    html = build_treemap_html(_rows(), lens="pnl", width=960.0, height=360.0)
    assert "40.0%" in html  # weight
    assert "+75.0%" in html  # lifetime
    assert "+2.0%" in html  # today


def test_tiles_are_positioned_in_percent_so_the_map_fills_any_width() -> None:
    rows = [
        _row("AAA", "Tech", 60.0, 5, 0, "ok"),
        _row("BBB", "Tech", 40.0, 5, 0, "ok"),
    ]
    html = build_treemap_html(rows, lens="pnl", width=1000.0, height=300.0, flat=True)
    assert "left:0.000%" in html
    assert "width:calc(60.000% - 2px)" in html
    assert "left:0.0px" not in html  # no px left offsets


def test_a_sliver_tile_carries_no_wrapped_label() -> None:
    rows = [
        _row("BIG", "Tech", 97.0, 5, 0, "ok"),
        _row("NVDA", "Tech", 3.0, 5, 0, "ok"),
    ]
    html = build_treemap_html(rows, lens="pnl", width=1000.0, height=360.0, flat=True)
    # NVDA's tile is ~30px wide: its ticker appears only in the hover tip
    assert html.count("NVDA") == 1
