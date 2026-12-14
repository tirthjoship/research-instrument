"""Hero metric row for the portfolio tab."""

from __future__ import annotations

from adapters.visualization.components.tooltip import tooltip


def build_hero_html(
    *,
    book_value: float,
    cost: float,
    pnl: float,
    pnl_pct: float,
    act_on: int,
    total_positions: int,
    top5: float,
) -> str:
    pnl_color = "var(--ri-green)" if pnl >= 0 else "var(--ri-crimson)"
    sign = "+" if pnl >= 0 else "-"
    abs_pnl = abs(pnl)
    # warm only when there is something to act on (colour only for problems)
    act_color = "#B45309" if act_on else "var(--ri-ink)"
    review_tip = tooltip("Act on", "Act on")
    conc_tip = tooltip("Concentration (top 5)", "Concentration")
    return (
        '<div class="ri-metric-row">'
        "<div>"
        '<div class="ri-metric-lab">Book value</div>'
        f'<div class="ri-metric-num">${book_value:,.0f}</div>'
        f'<div style="font-size:.72rem;color:var(--ri-muted);">cost ${cost:,.0f}</div>'
        "</div>"
        "<div>"
        '<div class="ri-metric-lab">Total P&amp;L</div>'
        f'<div class="ri-metric-num" style="color:{pnl_color};">{sign}${abs_pnl:,.0f}'
        f'<span style="font-size:.9rem;color:{pnl_color};margin-left:.4rem;">'
        f"({sign}{abs(pnl_pct):.1f}%)</span></div>"
        '<div style="font-size:.72rem;color:var(--ri-muted);">lifetime</div>'
        "</div>"
        "<div>"
        f'<div class="ri-metric-lab">{review_tip}</div>'
        f'<div class="ri-metric-num" style="color:{act_color};">{act_on}</div>'
        f'<div style="font-size:.72rem;color:var(--ri-muted);">this week, on Home · {total_positions} positions</div>'
        "</div>"
        "<div>"
        f'<div class="ri-metric-lab">{conc_tip}</div>'
        f'<div class="ri-metric-num">{top5:.0f}%</div>'
        '<div style="font-size:.72rem;color:var(--ri-muted);">top 5 of book</div>'
        "</div>"
        "</div>"
    )
