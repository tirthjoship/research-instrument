# tests/test_portfolio_review.py
from adapters.visualization.components.portfolio_review import build_home_pointer_html


def test_pointer_defers_to_home():
    html = build_home_pointer_html()
    assert "Actions and research for this week are on Home." in html
    assert "Nothing needs review" not in html
    assert "discipline rule" not in html
