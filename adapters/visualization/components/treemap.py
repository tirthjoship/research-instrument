"""Treemap colour lenses + HTML builder for the portfolio book view.

Tiles are display-only (no click) — a raw HTML anchor's ?inspect=TICKER
click used to drive the shared inspect panel, but that pattern caused real
browser navigations on Streamlit Cloud, wiping session state. Use the
"Inspect a holding" selectbox (positions.py) to open a holding's detail.
"""

from __future__ import annotations

from typing import Any

from adapters.visualization.components.squarify import squarify
from adapters.visualization.portfolio_view import PortfolioRow

LENSES: tuple[str, str, str] = ("pnl", "today", "verdict")

# Quiet palette (dashboard-design: colour only for problems). Gains are pale
# tints of the up token, flat is grey, and intensity grows toward losses.
# (upper-exclusive bound, bg, fg) — capped at ±25
_PNL_BINS = [
    (25.0, "#CFE9DD", "#0B5A3E"),
    (8.0, "#E1F1E9", "#0B5A3E"),
    (0.0, "#EEF1F0", "#33363B"),
    (-8.0, "#F9DADB", "#8A1F24"),
    (-25.0, "#F1A7AA", "#5C1215"),
]
_PNL_FLOOR = ("#D23F45", "#FFFFFF")

_VERDICT_COLORS = {
    "REDUCE": ("#D23F45", "#FFFFFF"),
    "TRIM": ("#F1A7AA", "#5C1215"),
    "REVIEW": ("#F6E3B4", "#6B4A00"),
    "HOLD": ("#EEF0F2", "#33363B"),
    "ADD_OK": ("#EEF0F2", "#33363B"),
    # concentration status from the weekly review (My Portfolio glance tiles):
    # healthy is grey; only the two problem states carry colour.
    "trim": ("#D23F45", "#FFFFFF"),
    "stop adding": ("#F6E3B4", "#6B4A00"),
    "ok": ("#EEF0F2", "#33363B"),
}
_VERDICT_DEFAULT = ("#F4F5F6", "#66666D")


def _bin(value: float) -> tuple[str, str]:
    if value >= 25.0:
        return _PNL_BINS[0][1], _PNL_BINS[0][2]
    if value >= 8.0:
        return _PNL_BINS[1][1], _PNL_BINS[1][2]
    if value >= 0.0:
        return _PNL_BINS[2][1], _PNL_BINS[2][2]
    if value > -8.0:
        return _PNL_BINS[3][1], _PNL_BINS[3][2]
    if value > -25.0:
        return _PNL_BINS[4][1], _PNL_BINS[4][2]
    return _PNL_FLOOR


def lens_color(row: dict[str, Any], lens: str) -> tuple[str, str]:
    """Return (background, foreground) hex for a holding under ``lens``."""
    if lens == "pnl":
        return _bin(float(row.get("pnl") or 0.0))
    if lens == "today":
        # amplify intraday so small daily moves are legible, same bins
        return _bin(float(row.get("today") or 0.0) * 5.0)
    return _VERDICT_COLORS.get(str(row.get("verdict") or ""), _VERDICT_DEFAULT)


# ---------------------------------------------------------------------------
# HTML builder — squarified treemap (sector-grouped or flat)
# ---------------------------------------------------------------------------

_SECTOR_LABELS: dict[str, str] = {
    "Tech": "Technology",
    "Fin": "Financials",
    "Cons": "Consumer",
    "Indus": "Industrials",
    "Comm": "Communications",
    "Mat": "Materials",
    "Util": "Utilities",
    "RE": "Real Estate",
}


def _lens_value_str(row: PortfolioRow, lens: str) -> str:
    if lens == "today":
        return f"{'+' if row.today >= 0 else ''}{row.today:.1f}%"
    if lens == "pnl":
        return f"{'+' if row.pnl >= 0 else ''}{row.pnl:.1f}%"
    return row.verdict


def _pos(x: float, y: float, w: float, h: float, cw: float, gap: float) -> str:
    """Horizontal geometry in % of the canvas width so the map fills any
    container width (a px layout left a grey hole on wide screens)."""
    return (
        f"left:{x / cw * 100:.3f}%;top:{y:.1f}px;"
        f"width:calc({w / cw * 100:.3f}% - {gap:.0f}px);"
        f"height:{max(h - gap, 0):.1f}px;"
    )


def _tile_html(
    row: PortfolioRow,
    lens: str,
    x: float,
    y: float,
    w: float,
    h: float,
    cw: float = 1000.0,
) -> str:
    bg, fg = lens_color(
        {"pnl": row.pnl, "today": row.today, "verdict": row.verdict}, lens
    )
    area = w * h
    # a label never wraps letter by letter: thin tiles stay unlabelled
    show = area > 1100 and w >= 46
    big = area > 4200 and w >= 70
    label = ""
    if show:
        fs = ".9rem" if big else ".68rem"
        label = (
            f"<div style=\"font-family:'Fraunces',serif;font-weight:700;"
            f"font-size:{fs};line-height:1;white-space:nowrap;overflow:hidden;"
            f'text-overflow:ellipsis;">{row.ticker}</div>'
        )
        if big:
            label += (
                f"<div style=\"font-family:'IBM Plex Mono',monospace;font-size:.62rem;"
                f'font-weight:600;">{_lens_value_str(row, lens)}</div>'
            )
    tip = (
        '<div class="pf-tip">'
        f'<div class="pf-tip-tt">{row.ticker} · {row.verdict or "—"}</div>'
        f'<div class="pf-tip-row"><span>Weight</span><b>{row.weight:.1f}%</b></div>'
        f'<div class="pf-tip-row"><span>Lifetime</span>'
        f'<b>{"+" if row.pnl >= 0 else ""}{row.pnl:.1f}%</b></div>'
        f'<div class="pf-tip-row"><span>Today</span>'
        f'<b>{"+" if row.today >= 0 else ""}{row.today:.1f}%</b></div>'
        "</div>"
    )
    return (
        f'<div class="pf-tile" style="{_pos(x, y, w, h, cw, 2)}'
        f'background:{bg};color:{fg};">{label}{tip}</div>'
    )


def build_treemap_html(
    rows: list[PortfolioRow],
    *,
    lens: str,
    width: float,
    height: float,
    flat: bool = False,
) -> str:
    """Return a self-contained HTML string for the portfolio treemap.

    Args:
        rows: Holdings to render.
        lens: Colour lens — ``"pnl"``, ``"today"``, or ``"verdict"``.
        width: Canvas width in pixels.
        height: Canvas height in pixels.
        flat: If ``True``, skip sector grouping and pack all tiles together.

    Returns:
        HTML string (``<div class="pf-stage">…</div>``) or empty string when
        ``rows`` is empty.
    """
    if not rows:
        return ""
    tiles: list[str] = []
    if flat:
        ordered = sorted(rows, key=lambda r: r.weight, reverse=True)
        rects = squarify([r.weight for r in ordered], 0.0, 0.0, width, height)
        for rect in rects:
            r = ordered[rect.index]
            tiles.append(_tile_html(r, lens, rect.x, rect.y, rect.w, rect.h, width))
    else:
        by_sec: dict[str, list[PortfolioRow]] = {}
        for r in rows:
            by_sec.setdefault(r.sector, []).append(r)
        secs = sorted(
            by_sec.items(),
            key=lambda kv: sum(x.weight for x in kv[1]),
            reverse=True,
        )
        sec_weights = [sum(x.weight for x in items) for _, items in secs]
        sec_rects = squarify(sec_weights, 0.0, 0.0, width, height)
        for rect in sec_rects:
            name, items = secs[rect.index]
            sw = sum(x.weight for x in items)
            label = _SECTOR_LABELS.get(name, name)
            tiles.append(
                f'<div class="pf-sec" style="{_pos(rect.x, rect.y, rect.w, rect.h, width, 3)}">'
                f'<div class="pf-sechdr"><span>{label}</span>'
                f"<span>{sw:.0f}%</span></div></div>"
            )
            items_sorted = sorted(items, key=lambda r: r.weight, reverse=True)
            inner = squarify(
                [r.weight for r in items_sorted],
                rect.x,
                rect.y + 16,
                rect.w - 3 * width / 1000.0,
                rect.h - 3 - 16,
            )
            for ir in inner:
                tiles.append(
                    _tile_html(
                        items_sorted[ir.index], lens, ir.x, ir.y, ir.w, ir.h, width
                    )
                )
    return (
        f'<div class="pf-stage" style="height:{height:.0f}px;">{"".join(tiles)}</div>'
    )
