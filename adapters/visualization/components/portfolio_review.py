"""Needs-review collapsed cards for the portfolio tab.

Each card is a display-only summary; positions.py renders a real st.button
right after it to open the shared detail panel via
portfolio_detail.PORTFOLIO_INSPECT_STATE_KEY. (A raw HTML anchor's
?inspect=TICKER click used to drive this directly, but caused real browser
navigations on Streamlit Cloud, wiping session state.)
"""

from __future__ import annotations

from adapters.visualization.portfolio_view import PortfolioRow

_CLS = {"REDUCE": "reduce", "TRIM": "trim", "REVIEW": "review"}
_PILL = {
    "REDUCE": ("#FEE2E2", "#991B1B"),
    "TRIM": ("#FEF3C7", "#92400E"),
    "REVIEW": ("#DBEAFE", "#1E40AF"),
}


def build_review_card_html(row: PortfolioRow) -> str:
    cls = _CLS.get(row.verdict, "review")
    bg, fg = _PILL.get(row.verdict, ("#F1F5F9", "#475569"))
    pnl_color = "#16A34A" if row.pnl >= 0 else "#DC2626"
    sign = "+" if row.pnl >= 0 else ""
    why = row.why or "Discipline rule fired — review."
    return (
        f'<div class="pf-review {cls}">'
        '<div style="display:flex;align-items:center;gap:.6rem;flex-wrap:wrap;">'
        f"<span style=\"font-family:'Fraunces',serif;font-weight:700;font-size:1.1rem;\">{row.ticker}</span>"
        f'<span style="color:var(--ri-muted);font-size:.76rem;">{row.weight:.1f}% · {row.sector}</span>'
        f'<span style="padding:2px 8px;border-radius:11px;font-size:.66rem;font-weight:700;'
        f'background:{bg};color:{fg};">{row.verdict}</span>'
        f"<span style=\"margin-left:auto;font-family:'IBM Plex Mono',monospace;"
        f'font-weight:700;color:{pnl_color};">{sign}{row.pnl:.1f}%</span>'
        "</div>"
        f'<div style="margin-top:5px;font-size:.8rem;color:#334155;">{why}</div>'
        "</div>"
    )


def build_home_pointer_html() -> str:
    """My Portfolio has no verdict of its own; Home is the one source of actions."""
    return (
        '<div style="border:1px solid #E2E8F0;background:#F8FAFC;border-radius:10px;'
        'padding:12px 16px;font-size:.88rem;color:#334155;">'
        "Actions and research for this week are on Home."
        "</div>"
    )
