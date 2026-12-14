"""Weekly review page builders: header, Look-into cards, idea cards, show-all rows.

Pure functions over the ``WeeklyReview`` read model, returning HTML strings for
``st.markdown(..., unsafe_allow_html=True)`` (or plain rows for a table). No AI
text here: every line is a deterministic fact, and a missing fact reads
"data unavailable" — never a flag. Actions live only in Act on (ADR-069), so a
card states the concentration rule's status but never names an action.
"""

from __future__ import annotations

import html as _html
from datetime import date

from adapters.visualization.components.evidence_chip import render_evidence_chip_by_key
from adapters.visualization.components.proof_tile import render_tile
from application.weekly_review_use_case import HoldingFacts, IdeaShell, WeeklyReview
from domain.clustering import Cluster
from domain.money_flow import (
    INST_CHANGE_FIRE_PCT,
    REL_ACC_FIRE,
    SHORT_CHANGE_FIRE,
    SHORT_FLOAT_MIN,
    FlowFacts,
    flow_deteriorating,
    revisions_down,
)

NA = "data unavailable"

_LABEL = (
    "font-family:'IBM Plex Mono',monospace;font-size:10px;text-transform:uppercase;"
    "letter-spacing:.04em;color:#5b7178;margin-top:9px"
)
_BODY = "font-size:12.5px;line-height:1.55;color:#14181F"
_FOOT = "font-size:11px;color:#94a8ad;margin-top:8px"

_CONCENTRATION_CARD = {
    "trim": "Over a hard limit (stock or its sector) — the sized step is in Act on.",
    "stop_adding": "Over a soft limit (stock or its sector) — stop adding.",
    "ok": "Within the stock and sector limits.",
}
_CONCENTRATION_ROW = {
    "trim": "Hard limit — see Act on",  # stock or sector
    "stop_adding": "Soft limit — stop adding",
    "ok": "Within limits",
}


def _e(text: object) -> str:
    return _html.escape(str(text))


def _pct(fraction: float | None, digits: int = 0, signed: bool = False) -> str:
    """A fraction (0.25) as a percent string (25%)."""
    if fraction is None:
        return NA
    sign = "+" if signed else ""
    return f"{fraction * 100:{sign}.{digits}f}%"


def _points(value: float | None, digits: int = 0, signed: bool = False) -> str:
    """A value already in percent points (72.0) as a percent string (72%)."""
    if value is None:
        return NA
    sign = "+" if signed else ""
    return f"{value:{sign}.{digits}f}%"


def _day(d: date | None) -> str:
    return d.isoformat() if d is not None else "date unavailable"


def _section(title: str, lines: list[str]) -> str:
    body = "<br>".join(_e(ln) for ln in lines)
    return f'<div style="{_LABEL}">{_e(title)}</div><div style="{_BODY}">{body}</div>'


# --- header ------------------------------------------------------------------


def review_header_html(
    as_of: str,
    regime: str,
    vs_market: float | None,
    systematic_share: float | None,
    enb: float | None,
    beta: float | None,
    data_gaps: int,
    brief_as_of: str | None = None,
) -> str:
    """Week, regime and data-gap count, then four book tiles. No screen tile.

    The tiles come from the brief; when its date differs from the review's,
    each tile says so.
    """
    dated = (
        f" (brief as of {brief_as_of})" if brief_as_of and brief_as_of != as_of else ""
    )
    gaps = (
        "no data gaps"
        if data_gaps == 0
        else f"{data_gaps} data gap{'s' if data_gaps != 1 else ''}"
    )
    top = (
        f'<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;'
        f'margin-bottom:8px;{_BODY}">'
        f'<span style="font-family:Fraunces,serif;font-weight:800;font-size:16px">'
        f"Week of {_e(as_of)}</span>"
        f"<span style=\"font-family:'IBM Plex Mono';font-size:10px;text-transform:uppercase;"
        f'color:#0F6E80;background:#e6f1f3;border-radius:6px;padding:2px 7px">'
        f"Regime {_e(regime)}</span>"
        f'<span style="font-size:12px;color:#5b7178">{_e(gaps)}</span></div>'
    )
    tiles = [
        render_tile(
            label=render_evidence_chip_by_key("vs_market_1y", compact=True),
            number=NA if vs_market is None else f"{vs_market:+.1f}%",
            sub=f"realized, vs SPY{dated}",
        ),
        render_tile(
            label=render_evidence_chip_by_key("systematic_share", compact=True),
            number=_pct(systematic_share),
            sub=f"of book risk from shared factors{dated}",
        ),
        render_tile(
            label=render_evidence_chip_by_key("enb", compact=True),
            number=NA if enb is None else f"{enb:.1f}",
            sub=f"independent bets in the book{dated}",
        ),
        render_tile(
            label=render_evidence_chip_by_key("net_beta", compact=True),
            number=NA if beta is None else f"{beta:.2f}",
            sub=f"moves vs the market{dated}",
        ),
    ]
    grid = (
        '<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:12px">'
        f'{"".join(tiles)}</div>'
    )
    return f"<div>{top}{grid}</div>"


# --- graphics ------------------------------------------------------------------
# Colours: dataviz reference palette, validated (scripts/validate_palette.js,
# light surface): categorical slots 1-5 for the driver split; status colours
# only where an ADR-070 rule fires, always with an icon and a label.

_INK = "#14181F"
_MUTED = "#5b7178"
_PRICE = "#257de0"  # categorical slot 1
_SMA = "#94a8ad"  # recessive reference line
_DRIVERS = (
    ("market", "Market", "#257de0"),
    ("sector", "Sector", "#f47230"),
    ("rates", "Rates", "#00b894"),
    ("usd", "USD", "#f2a600"),
    ("own", "Own", "#ee7fac"),
)
_GOOD_TEXT = "#006c10"
_CRITICAL = "#dc3c3d"
_WARNING = "#fbb315"
_SERIOUS = "#f18a59"

_W, _H, _PAD, _LABEL_W = 400, 84, 6, 52


def trend_svg(closes: tuple[float, ...], smas: tuple[float, ...]) -> str:
    """One year of weekly closes with the 200-day line, both labelled at the end."""
    if len(closes) < 2 or len(smas) != len(closes):
        return ""
    lo, hi = min(*closes, *smas), max(*closes, *smas)
    span = (hi - lo) or 1.0
    plot_w = _W - _LABEL_W - 2 * _PAD
    step = plot_w / (len(closes) - 1)

    def xy(i: int, v: float) -> tuple[float, float]:
        return _PAD + i * step, _PAD + (hi - v) / span * (_H - 2 * _PAD)

    def line(vals: tuple[float, ...]) -> str:
        return " ".join(
            f"{x:.1f},{y:.1f}" for x, y in (xy(i, v) for i, v in enumerate(vals))
        )

    n = len(closes)
    xp, yp = xy(n - 1, closes[-1])
    _, ys = xy(n - 1, smas[-1])
    if abs(yp - ys) < 11:  # keep the two end labels apart
        mid = (yp + ys) / 2
        yp, ys = (mid - 6, mid + 6) if closes[-1] >= smas[-1] else (mid + 6, mid - 6)
    lo_y, hi_y = _PAD + 7, _H - _PAD
    yp, ys = min(max(yp, lo_y), hi_y), min(max(ys, lo_y), hi_y)
    hits = "".join(
        f'<circle cx="{xy(i, v)[0]:.1f}" cy="{xy(i, v)[1]:.1f}" r="6" fill="transparent">'
        f"<title>{_e(f'{n - 1 - i} wk ago: {v:,.2f} · 200-day {smas[i]:,.2f}')}</title>"
        "</circle>"
        for i, v in enumerate(closes)
    )
    lx = _W - _LABEL_W + 2
    return (
        f'<svg data-chart="trend" viewBox="0 0 {_W} {_H}" width="100%" '
        f'style="max-width:{_W}px;display:block" role="img" '
        f'aria-label="One-year weekly price against its 200-day line">'
        f"<title>{_e(f'Last {closes[-1]:,.2f} · 200-day {smas[-1]:,.2f}')}</title>"
        f'<polyline points="{line(smas)}" fill="none" stroke="{_SMA}" '
        f'stroke-width="1.5" stroke-dasharray="4 3"/>'
        f'<polyline points="{line(closes)}" fill="none" stroke="{_PRICE}" '
        f'stroke-width="2" stroke-linejoin="round"/>'
        f'<circle cx="{xp:.1f}" cy="{xy(n - 1, closes[-1])[1]:.1f}" r="4" '
        f'fill="{_PRICE}" stroke="#fff" stroke-width="2"/>'
        f'<text x="{lx}" y="{yp + 3:.1f}" font-size="10" fill="{_INK}">Price</text>'
        f'<text x="{lx}" y="{ys + 3:.1f}" font-size="10" fill="{_MUTED}">200-day</text>'
        f"{hits}</svg>"
    )


def _range_line(closes: tuple[float, ...]) -> str:
    """The chart autoscales, so state its price range in words."""
    if len(closes) < 2:
        return ""
    lo, hi = min(closes), max(closes)
    return (
        f'<div style="font-size:10.5px;color:{_MUTED}">'
        f"Range {lo:,.2f}–{hi:,.2f} ({(hi / lo - 1) * 100:.0f}% low to high)</div>"
    )


def driver_bar_html(split: object) -> str:
    """Share of variance by driver as one 100% bar, with a labelled legend."""
    if split is None:
        return f'<div style="{_BODY}">{NA}</div>'
    vals = [max(float(getattr(split, k) or 0.0), 0.0) for k, _, _ in _DRIVERS]
    total = sum(vals) or 1.0
    segs = []
    for (key, name, colour), v in zip(_DRIVERS, vals, strict=True):
        pct = round(v / total * 100, 1)
        hide = ";display:none" if pct < 0.5 else ""
        segs.append(
            f'<span data-seg="{key}" style="flex:{pct}{hide};background:{colour};'
            f'border-radius:4px" title="{_e(name)} {pct:.0f}%"></span>'
        )
    legend = " ".join(
        f'<span style="white-space:nowrap;margin-right:8px">'
        f'<span style="display:inline-block;width:8px;height:8px;border-radius:2px;'
        f'background:{c};margin-right:4px"></span>{_e(n)} {_pct(getattr(split, k))}</span>'
        for k, n, c in _DRIVERS
    )
    return (
        f'<div data-chart="drivers" style="display:flex;gap:2px;height:10px;'
        f'margin:4px 0 6px">{"".join(segs)}</div>'
        f'<div style="font-size:11.5px;color:{_INK};line-height:1.6">{legend}</div>'
    )


def _chip(text: str, fired: bool = False) -> str:
    if fired:
        style = f"border:1.5px solid {_SERIOUS};background:#fdf1ea;color:{_INK};"
        return (
            f'<span data-flag="fired" style="{style}border-radius:999px;padding:2px 9px;'
            f'font-size:11.5px;display:inline-block;margin:0 6px 6px 0">'
            f"⚠ {_e(text)}</span>"
        )
    return (
        f'<span style="border:1px solid #d6e0e3;background:#f7fafb;color:{_INK};'
        f"border-radius:999px;padding:2px 9px;font-size:11.5px;display:inline-block;"
        f'margin:0 6px 6px 0">{_e(text)}</span>'
    )


def _arrow(v: float | None, shown: float | None = None) -> str:
    """▲/▼ for the sign of a change; none when it rounds to zero as shown."""
    if v is None or round(shown if shown is not None else v, 1) == 0:
        return ""
    return "▲ " if v > 0 else "▼ "


def _at(text: str, anchor: str, arrow: str) -> str:
    """Put the arrow right before the number it describes (after ``anchor``)."""
    return text.replace(anchor, anchor + arrow, 1) if arrow else text


def _flow_chips(f: FlowFacts, rel_acc: float | None) -> str:
    inst_text, ins_text, short_text, acc_text, pc_text, earn_text = _flow_lines(
        f, rel_acc
    )
    inst_fire = (
        f.inst_top_holders_change_pct is not None
        and f.inst_top_holders_change_pct < INST_CHANGE_FIRE_PCT
    )
    short_fire = (
        f.short_change_pct is not None
        and f.short_pct_float is not None
        and f.short_change_pct > SHORT_CHANGE_FIRE
        and f.short_pct_float >= SHORT_FLOAT_MIN
    )
    acc_fire = rel_acc is not None and rel_acc < REL_ACC_FIRE
    chips = [
        _chip(
            _at(inst_text, "top holders ", _arrow(f.inst_top_holders_change_pct)),
            inst_fire,
        ),
        _chip(_at(ins_text, "6m net ", _arrow(f.insider_net_shares_6m))),
        _chip(
            _at(
                short_text,
                "change ",
                _arrow(f.short_change_pct, (f.short_change_pct or 0) * 100),
            ),
            short_fire,
        ),
        _chip(acc_text, acc_fire),
        _chip(pc_text),
    ]
    if f.eps_revision_30d_pct is not None:
        chips.append(
            _chip(
                f"EPS estimates 30d {_arrow(f.eps_revision_30d_pct)}"
                f"{_points(f.eps_revision_30d_pct, 1, signed=True)}",
                bool(revisions_down(f)),
            )
        )
    chips.append(_chip(earn_text))
    return f'<div style="margin-top:4px">{"".join(chips)}</div>'


_LIMIT_BADGE = {
    "trim": ("Hard limit", _CRITICAL, "#fdeceb"),
    "stop_adding": ("Soft limit", _WARNING, "#fff6e0"),
    "ok": ("Within limits", "#b9c8cc", "#f7fafb"),
}


def _badges(h: HoldingFacts) -> str:
    out = []
    u = h.unrealized_pct
    if u is not None:
        shown = round(u * 100, 1)
        colour, bg, icon = (
            (_GOOD_TEXT, "#e9f6ec", "▲ ")
            if shown > 0
            else (_CRITICAL, "#fdeceb", "▼ ") if shown < 0 else (_INK, "#f7fafb", "")
        )
        out.append(
            f'<span title="Unrealized gain in CAD" style="font-size:12px;font-weight:600;'
            f'color:{colour};background:{bg};border-radius:6px;padding:2px 8px">'
            f"{icon}{_pct(u, 1, signed=True)}</span>"
        )
    label, border, bg = _LIMIT_BADGE.get(h.concentration, (NA, "#b9c8cc", "#fff"))
    out.append(
        f'<span title="Concentration status (ADR-069)" style="font-size:12px;'
        f"color:{_INK};border:1.5px solid {border};background:{bg};border-radius:6px;"
        f'padding:1px 8px">● {_e(label)}</span>'
    )
    return (
        '<span style="margin-left:auto;display:flex;gap:6px;align-items:center">'
        f'{"".join(out)}</span>'
    )


# --- look-into card ----------------------------------------------------------


def _cluster_lines(
    h: HoldingFacts, cluster: Cluster | None, cluster_names: tuple[str, ...]
) -> list[str]:
    if cluster is None:
        return [NA]
    names = cluster_names or cluster.members
    others = [n for n in names if n != h.ticker]
    share = _pct(cluster.book_share)
    if not others:
        if h.split is None:
            return [
                f"On its own — too little shared history to group it ({share} of book)."
            ]
        return [
            f"On its own — no other holding moves closely with it ({share} of book)."
        ]
    corr = NA if cluster.avg_corr is None else f"{cluster.avg_corr:.2f}"
    return [
        f"Moves with {', '.join(others)}",
        f"Average correlation {corr} · {share} of book together",
    ]


def _flow_lines(f: FlowFacts, rel_acc: float | None) -> list[str]:
    asof = f"(as of {_day(f.facts_as_of)})"
    if f.inst_held_pct is None and f.inst_top_holders_change_pct is None:
        inst = f"Institutions {NA}"
    else:
        inst = (
            f"Institutions {_points(f.inst_held_pct)} held · top holders "
            f"{_points(f.inst_top_holders_change_pct, 1, signed=True)} "
            f"(13F as of {_day(f.inst_report_date)})"
        )
    insiders = (
        f"Insiders 6m net {NA}"
        if f.insider_net_shares_6m is None
        else f"Insiders 6m net {f.insider_net_shares_6m:+,.0f} shares {asof}"
    )
    if f.short_pct_float is None and f.short_change_pct is None:
        short = f"Short interest {NA}"
    else:
        short = (
            f"Short interest {_pct(f.short_pct_float, 1)} of float · change "
            f"{_pct(f.short_change_pct, 1, signed=True)} (as of {_day(f.short_as_of)})"
        )
    acc = (
        f"Accumulation vs sector {NA}"
        if rel_acc is None
        else f"Accumulation vs sector {rel_acc:.2f}× {asof}"
    )
    pc = (
        f"Put/call (open interest) {NA}"
        if f.put_call_oi is None
        else f"Put/call (open interest) {f.put_call_oi:.2f} {asof}"
    )
    earn = (
        f"Next earnings {NA}"
        if f.next_earnings is None
        else f"Next earnings {f.next_earnings.isoformat()}"
    )
    return [inst, insiders, short, acc, pc, earn]


def _trend_lines(h: HoldingFacts) -> list[str]:
    if h.below_trend is None:
        trend = f"200-day line {NA}"
    else:
        trend = f"{'Below' if h.below_trend else 'Above'} the 200-day line"
    return [trend, f"Unrealized {_pct(h.unrealized_pct, 1, signed=True)}"]


def look_into_card_html(
    h: HoldingFacts, cluster: Cluster | None, cluster_names: tuple[str, ...]
) -> str:
    """One Look-into card: badges, trend chart, driver bar, flow chips, cluster."""
    rank = f"#{h.rank} · " if h.rank is not None else ""
    head = (
        f'<div style="display:flex;align-items:baseline;gap:10px;flex-wrap:wrap">'
        f'<span style="font-family:Fraunces,serif;font-weight:800;font-size:16px">'
        f"{_e(h.ticker)}</span>"
        f'<span style="font-size:12px;color:#5b7178">{_e(rank)}{_pct(h.weight, 1)} of book'
        f" · {_e(h.sector or NA)}</span>{_badges(h)}</div>"
    )
    trend = (
        f'<div style="{_LABEL}">Trend and position · 1 year, weekly</div>'
        f"{trend_svg(h.trend_closes, h.trend_sma)}{_range_line(h.trend_closes)}"
        f'<div style="{_BODY}">{"<br>".join(_e(x) for x in _trend_lines(h))}</div>'
    )
    drivers = f'<div style="{_LABEL}">What drives it</div>{driver_bar_html(h.split)}'
    grid = (
        '<div style="display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);'
        f'gap:18px"><div>{trend}</div><div>{drivers}</div></div>'
    )
    sections = (
        grid
        + f'<div style="{_LABEL}">Money flow</div>'
        + _flow_chips(h.flow, h.rel_accumulation)
        + _section("Your cluster", _cluster_lines(h, cluster, cluster_names))
        + _section("Concentration", [_CONCENTRATION_CARD.get(h.concentration, NA)])
    )
    return (
        f'<div class="ws-card" data-card="look-into" '
        f'style="padding:12px 16px;margin-bottom:6px">{head}{sections}</div>'
    )


# --- show all ----------------------------------------------------------------


def _flow_status(h: HoldingFacts) -> str:
    verdict = flow_deteriorating(h.flow, h.rel_accumulation)
    if verdict is None:
        return NA
    return "Deteriorating" if verdict else "Steady"


def show_all_rows(r: WeeklyReview) -> list[dict[str, str]]:
    """Every holding, one row each, in the review's order."""
    members = {c.id: c.members for c in r.clusters}
    rows: list[dict[str, str]] = []
    for h in r.holdings:
        mates = members.get(h.cluster_id, (h.ticker,))
        trend = (
            NA
            if h.below_trend is None
            else ("Below 200-day" if h.below_trend else "Above 200-day")
        )
        nxt = h.flow.next_earnings
        rows.append(
            {
                "Ticker": h.ticker,
                "Weight": _pct(h.weight, 1),
                "Cluster": f"#{h.cluster_id} ({', '.join(mates)})",
                "Concentration": _CONCENTRATION_ROW.get(h.concentration, NA),
                "Trend": trend,
                "Flow": _flow_status(h),
                "Earnings": NA if nxt is None else nxt.isoformat(),
            }
        )
    return rows


# --- ideas -------------------------------------------------------------------


def idea_card_html(i: IdeaShell) -> str:
    """A screen idea: score, reason, overlap with the book. Not tracked yet."""
    corr = (
        NA
        if i.max_corr_to_book_clusters is None
        else f"{i.max_corr_to_book_clusters:.2f}"
    )
    return (
        f'<div class="ws-card" data-card="idea" style="padding:10px 14px;margin-bottom:6px">'
        f'<div style="display:flex;align-items:baseline;gap:10px">'
        f'<span style="font-family:Fraunces,serif;font-weight:800;font-size:15px">'
        f"{_e(i.ticker)}</span>"
        f'<span style="font-size:12px;color:#5b7178">screen score {i.composite:.2f}'
        f" · max correlation to your clusters {_e(corr)}</span></div>"
        f'<div style="{_BODY}">{_e(i.why)}</div>'
        f'<div style="{_FOOT}">Paper tracking starts in P2b-2.</div></div>'
    )
