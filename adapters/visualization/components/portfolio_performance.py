"""Portfolio-vs-SPY cumulative return chart (attributed actual, no projection)."""

from __future__ import annotations

import plotly.graph_objects as go

from adapters.visualization.components.charts import apply_dossier_template


def window_alpha(port_pct: list[float], spy_pct: list[float]) -> float | None:
    """Gap between the two lines at the right edge: same window, same dates.

    The old badge subtracted SPY's 1-year return from the lifetime P&L, two
    different windows. This reads both ends of the chart the reader sees.
    """
    if not port_pct or not spy_pct:
        return None
    # from the rounded end labels, so the badge always equals their difference
    return round(round(port_pct[-1], 1) - round(spy_pct[-1], 1), 1)


_BOOK = "#0F6E80"  # app teal: the book's entity colour
_MARKET = "#9AA0A8"  # grey: the comparison series


def build_perf_figure(
    *, port_pct: list[float], spy_pct: list[float], labels: list[str]
) -> go.Figure:
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=labels,
            y=spy_pct,
            name="SPY",
            mode="lines",
            line={"color": _MARKET, "width": 1.5, "dash": "dash"},
            hovertemplate="SPY %{y:+.1f}%<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=labels,
            y=port_pct,
            name="Portfolio",
            mode="lines",
            line={"color": _BOOK, "width": 2},
            hovertemplate="Book %{y:+.1f}%<extra></extra>",
        )
    )
    # name each line at its right end instead of a legend
    for ys, text, color in ((port_pct, "Book", _BOOK), (spy_pct, "SPY", _MARKET)):
        if ys:
            fig.add_annotation(
                x=labels[-1],
                y=ys[-1],
                text=f"{text} {ys[-1]:+.1f}%",
                showarrow=False,
                xanchor="left",
                xshift=6,
                font={"size": 11, "color": color},
            )
    fig.update_layout(
        height=240,
        showlegend=False,
        hovermode="x unified",
        margin={"l": 40, "r": 96, "t": 10, "b": 24},
    )
    fig = apply_dossier_template(fig)
    fig.update_yaxes(ticksuffix="%", zeroline=True, zerolinecolor="#D5D8DC")
    return fig
