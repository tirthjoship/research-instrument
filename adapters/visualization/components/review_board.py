"""Home board: the weekly review as one monitoring screen.

Pure builders over the ``WeeklyReview`` read model and the Act-on rows:
KPI tiles, the sector strip, the monitor grid with its Act-on side panel,
the ideas table, the holding detail panel and its Plotly trend chart.

Design (dashboard-design skill, Monitor grid + detail): calm until something
is wrong — teal for healthy data, amber for a soft limit or a fired signal,
red only for a hard limit. Explanations live in hover titles, not sentences.
Every action shown comes from an Act-on row (concentration, ADR-069); trend
and flow are facts, never actions.
"""

from __future__ import annotations

import html as _html
import re
from collections.abc import Sequence
from datetime import date
from typing import TYPE_CHECKING

import plotly.graph_objects as go

from application.weekly_review_use_case import HoldingFacts, IdeaShell, WeeklyReview
from domain.advisor import SECTOR_HARD, SECTOR_SOFT, STOCK_HARD, STOCK_SOFT
from domain.clustering import Cluster
from domain.money_flow import (
    EPS_REVISION_FIRE_PCT,
    INST_CHANGE_FIRE_PCT,
    REL_ACC_FIRE,
    SHORT_CHANGE_FIRE,
    SHORT_FLOAT_MIN,
    earnings_this_week,
    flow_deteriorating,
    revisions_down,
)

if TYPE_CHECKING:
    from adapters.visualization.advisor_view import ActOnRow

DASH = "—"
# Size and amount as the Act-on headline states them ("~2.9 sh", "≈$1,820").
_MONEY = re.compile(r"≈\$[\d,]+")
_SHARES = re.compile(r"~([\d.]+) sh")
# Driver colours: dataviz reference palette, categorical slots 1-5 (validated
# with scripts/validate_palette.js on the light surface).
_DRIVERS = (
    ("market", "Market", "#257de0"),
    ("sector", "Sector", "#f47230"),
    ("rates", "Rates", "#00b894"),
    ("usd", "USD", "#f2a600"),
    ("own", "Own", "#ee7fac"),
)
ACCENT = "#0F6E80"
WARN = "#c98a00"
DOWN = "#d23f45"
UP = "#0f7f57"
MUTED = "#66666d"

BOARD_CSS = f"""<style>
.rb{{font-variant-numeric:tabular-nums;color:#17171a}}
.rb-card{{background:#fff;border:1px solid rgba(0,0,0,.075);border-radius:12px;
 box-shadow:0 1px 2px rgba(0,0,0,.04)}}
.rb-top{{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:4px 0 12px}}
.rb-top h2{{font:600 22px/1.2 Fraunces,Georgia,serif;margin:0 6px 0 0;padding:0}}
.rb-pill{{border:1px solid rgba(0,0,0,.14);background:#fff;border-radius:999px;
 padding:2px 10px;font-size:12.5px;color:#48484d}}
.rb-kpis{{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:10px;margin-bottom:10px}}
.rb-kpi{{padding:10px 14px}}
.rb-kpi .l{{font-size:12.5px;color:{MUTED}}}
.rb-kpi .n{{font-size:24px;font-weight:600;line-height:1.25}}
.rb-kpi .s{{font-size:12.5px;color:{MUTED};white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.rb-kpi.alert{{border-color:rgba(210,63,69,.35);box-shadow:0 0 0 3px rgba(210,63,69,.06)}}
.rb-kpi.alert .n{{color:{DOWN}}}
.rb-sectors{{padding:10px 14px;margin-bottom:10px;display:grid;
 grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:8px 18px}}
.rb-lbl{{font-size:11.5px;color:{MUTED};text-transform:uppercase;letter-spacing:.04em;margin:0 0 6px}}
.rb-bl{{display:flex;justify-content:space-between;font-size:12.5px;gap:8px}}
.rb-bl b{{font-weight:600}}
.rb-bullet{{position:relative;height:20px;min-width:110px}}
.rb-bullet i{{position:absolute;top:6px;height:8px}}
.rb-bullet .t{{left:0;right:0;border-radius:4px;background:#f1f1ef}}
.rb-bullet .b{{left:0;border-radius:4px}}
.rb-bullet .k{{top:2px;height:16px;border-left:1.5px solid #17171a}}
.rb-grid{{overflow-x:auto;margin-bottom:6px}}
.rb table{{width:100%;border-collapse:collapse;font-size:13.5px}}
.rb table,.rb th,.rb td{{border-left:0;border-right:0;border-top:0}}
.rb table{{border:0}}
.rb th{{font-weight:500;font-size:12px;color:{MUTED};text-align:left;padding:8px 9px;
 border-bottom:1px solid rgba(0,0,0,.075);white-space:nowrap}}
.rb td{{padding:6px 9px;border-bottom:1px solid rgba(0,0,0,.075);vertical-align:middle;white-space:nowrap}}
.rb tr:last-child td{{border-bottom:0}}
.rb .r{{text-align:right}}
.rb .tk{{font-weight:600}}
.rb .rank{{font-size:11.5px;font-weight:600;color:{ACCENT}}}
.rb .mu{{color:{MUTED}}}
.rb .sub{{font-size:11.5px;color:{MUTED};margin-top:-3px}}
.rb .cell{{display:inline-block;padding:1px 8px;border-radius:6px;font-size:12.5px;color:{MUTED}}}
.rb .cell.hot{{background:rgba(201,138,0,.18);color:#6b4a00;font-weight:500}}
.rb .up{{color:{UP}}} .rb .dn{{color:{DOWN}}}
.rb .chip{{display:inline-block;border-radius:999px;padding:2px 10px;font-size:12.5px;
 border:1px solid rgba(0,0,0,.14);margin:0 4px 4px 0}}
.rb .chip.trim{{border-color:rgba(210,63,69,.5);color:#9b2227;background:rgba(210,63,69,.06)}}
.rb .chip.stop{{border-color:rgba(201,138,0,.55);color:#6b4a00;background:rgba(201,138,0,.08)}}
.rb .chip.glide{{border-color:rgba(15,110,128,.45);color:{ACCENT};background:rgba(15,110,128,.06)}}
.rb-side{{padding:10px 14px;margin-bottom:10px}}
.rb-acts{{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:8px;margin:4px 0 8px}}
.rb-act{{border:1px solid rgba(0,0,0,.075);border-radius:10px;padding:8px 10px}}
.rb-act.trim{{border-color:rgba(210,63,69,.4);background:rgba(210,63,69,.03)}}
.rb-act .h{{display:flex;justify-content:space-between;gap:8px;font-size:14px}}
.rb-act .k{{font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.04em}}
.rb-act .k.trim{{color:{DOWN}}} .rb-act .k.glide{{color:{ACCENT}}}
.rb-act .d{{font-size:12.5px;color:#48484d;margin-top:2px}}
.rb-stops{{display:flex;flex-wrap:wrap;align-items:center}}
.rb-mode{{font-size:11.5px;color:{MUTED}}}
.rb-sig{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}}
.rb-sig div.c{{border:1px solid rgba(0,0,0,.075);border-radius:10px;padding:7px 10px}}
.rb-sig div.c.hot{{border-color:rgba(201,138,0,.55);background:rgba(201,138,0,.07)}}
.rb-sig .l{{font-size:12px;color:{MUTED}}}
.rb-sig .v{{font-size:17px;font-weight:600}}
.rb-sig .d{{font-size:11.5px;color:{MUTED}}}
.rb-dh{{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;margin-bottom:4px}}
.rb-dh .big{{font:600 26px/1 Fraunces,Georgia,serif}}
.rb-badge{{font-size:12.5px;border-radius:6px;padding:2px 8px;font-weight:500}}
.rb-mini{{display:inline-block;vertical-align:middle;height:6px;width:120px;border-radius:3px;
 background:rgba(0,0,0,.1);margin-right:6px}}
.rb-mini i{{display:block;height:6px;border-radius:3px}}
</style>"""


def _e(text: object) -> str:
    return _html.escape(str(text), quote=True)


def _pct(fraction: float | None, digits: int = 1, signed: bool = False) -> str:
    if fraction is None:
        return DASH
    return f"{fraction * 100:{'+' if signed else ''}.{digits}f}%"


def _points(value: float | None, digits: int = 1, signed: bool = False) -> str:
    if value is None:
        return DASH
    return f"{value:{'+' if signed else ''}.{digits}f}%"


def driver_bar_html(split: object) -> str:
    """Share of variance by driver as one 100% bar, with a labelled legend."""
    if split is None:
        return f'<div class="mu">{DASH}</div>'
    vals = [max(float(getattr(split, k) or 0.0), 0.0) for k, _, _ in _DRIVERS]
    total = sum(vals) or 1.0
    segs = []
    for (key, name, colour), v in zip(_DRIVERS, vals, strict=True):
        pct = round(v / total * 100, 1)
        hide = ";display:none" if pct < 0.5 else ""
        segs.append(
            f'<span data-seg="{key}" style="flex:{pct}{hide};background:{colour};'
            f'border-radius:3px" title="{_e(name)} {pct:.0f}%"></span>'
        )
    legend = " ".join(
        f'<span style="white-space:nowrap;margin-right:8px">'
        f'<span style="display:inline-block;width:8px;height:8px;border-radius:2px;'
        f'background:{c};margin-right:4px"></span>{_e(n)} '
        f"{_pct(getattr(split, k), 0)}</span>"
        for k, n, c in _DRIVERS
    )
    return (
        f'<div data-chart="drivers" style="display:flex;gap:2px;height:10px;'
        f'margin:4px 0 6px">{"".join(segs)}</div>'
        f'<div style="font-size:12.5px;line-height:1.6">{legend}</div>'
    )


def sector_weights(review: WeeklyReview) -> list[tuple[str, float]]:
    """Book weight by sector, largest first."""
    out: dict[str, float] = {}
    for h in review.holdings:
        out[h.sector] = out.get(h.sector, 0.0) + h.weight
    return sorted(out.items(), key=lambda kv: -kv[1])


def bullet_html(weight: float, soft: float, hard: float, label: str) -> str:
    """Weight bar against soft/hard ticks; red past hard, amber past soft."""
    scale = max(weight, hard) * 1.18

    def x(v: float) -> str:
        return f"{v / scale * 100:.1f}%"

    colour = (
        DOWN if weight > hard else WARN if weight >= soft else "rgba(15,110,128,.55)"
    )
    tip = (
        f"{label}: {_pct(weight)} of book · soft {_pct(soft, 0)} · hard {_pct(hard, 0)}"
    )
    return (
        f'<div class="rb-bullet" data-chart="bullet" title="{_e(tip)}">'
        f'<i class="t"></i><i class="b" style="width:{x(weight)};background:{colour}"></i>'
        f'<i class="k" style="left:{x(soft)};opacity:.45"></i>'
        f'<i class="k" style="left:{x(hard)}"></i></div>'
    )


def spark_svg(
    closes: tuple[float, ...], smas: tuple[float, ...], below: bool | None
) -> str:
    """A 1-year weekly sparkline with the dashed 200-day line."""
    if len(closes) < 2 or len(smas) != len(closes):
        return f'<span class="mu">{DASH}</span>'
    w, h, p = 96, 26, 2
    lo, hi = min(*closes, *smas), max(*closes, *smas)
    span = (hi - lo) or 1.0
    step = (w - 2 * p) / (len(closes) - 1)

    def pts(vals: tuple[float, ...]) -> str:
        return " ".join(
            f"{p + i * step:.1f},{p + (hi - v) / span * (h - 2 * p):.1f}"
            for i, v in enumerate(vals)
        )

    colour = WARN if below else ACCENT
    ey = p + (hi - closes[-1]) / span * (h - 2 * p)
    return (
        f'<svg data-chart="spark" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        f'style="display:block;overflow:visible" role="img" '
        f'aria-label="One-year weekly price and 200-day line">'
        f'<polyline points="{pts(smas)}" fill="none" stroke="{MUTED}" '
        f'stroke-opacity=".7" stroke-width="1.2" stroke-dasharray="3 3"/>'
        f'<polyline points="{pts(closes)}" fill="none" stroke="{colour}" '
        f'stroke-width="1.5" stroke-linejoin="round"/>'
        f'<circle cx="{w - p:.1f}" cy="{ey:.1f}" r="2.5" fill="{colour}"/></svg>'
    )


# --- header and KPI tiles ---------------------------------------------------------


def week_label(as_of: str) -> str:
    try:
        d = date.fromisoformat(as_of)
    except ValueError:
        return f"Week of {as_of}"
    return f"Week of {d.strftime('%b')} {d.day}, {d.year}"


def board_header_html(review: WeeklyReview, book_label: str) -> str:
    regime = review.regime.replace("_", " ").capitalize()
    gaps = len(review.data_gaps)
    gap_pill = (
        f'<span class="rb-pill" title="{_e(", ".join(review.data_gaps))}">'
        f"{gaps} data gap{'s' if gaps != 1 else ''}</span>"
        if gaps
        else ""
    )
    return (
        f'<div class="rb rb-top"><h2>Weekly review</h2>'
        f'<span class="rb-pill">{_e(week_label(review.as_of))}</span>'
        f'<span class="rb-pill" title="Market regime from the weekly brief. '
        f'Descriptive only — no rule acts on it.">Regime · {_e(regime)}</span>'
        f'<span class="rb-pill">{_e(book_label)}</span>{gap_pill}</div>'
    )


def _flagged(h: HoldingFacts) -> bool:
    return bool(flow_deteriorating(h.flow, h.rel_accumulation)) or bool(
        revisions_down(h.flow)
    )


def kpi_tiles_html(review: WeeklyReview) -> str:
    hs = review.holdings
    hard = sum(1 for h in hs if h.concentration == "trim")
    soft = sum(1 for h in hs if h.concentration == "stop_adding")
    known = [h for h in hs if h.below_trend is not None]
    below = sum(1 for h in known if h.below_trend)
    flows = sum(1 for h in hs if _flagged(h))
    try:
        as_of = date.fromisoformat(review.as_of)
        earn = sum(1 for h in hs if earnings_this_week(h.flow, as_of))
    except ValueError:
        earn = 0
    big = max(review.clusters, key=lambda c: c.book_share, default=None)
    if big is None:
        big_num, big_sub = DASH, "no groups"
    else:
        big_num = _pct(big.book_share, 0)
        big_sub = (
            f"{' + '.join(big.members)} move together"
            if len(big.members) > 1
            else f"{big.members[0]} · moves alone"
        )
    tiles = [
        (
            "Over a limit",
            str(hard + soft),
            f"{hard} hard · {soft} soft",
            hard > 0,
            "Holdings over the ADR-069 stock limit (10% soft / 20% hard) or in a "
            "sector over 20% / 35%. Hard means a sized step is in Act on.",
        ),
        (
            "Below 200-day",
            str(below),
            f"of {len(known)} holdings",
            False,
            "Last close below the 200-day average. A fact and a ranking input — "
            "never an action on its own.",
        ),
        (
            "Flow flags",
            str(flows),
            "money leaving or estimates cut",
            False,
            "An ADR-070 rule fires: top holders cut over 2 pts, short interest up "
            "over 15% on 3%+ of float, accumulation under 0.85× sector, or EPS "
            "estimates cut over 1% in 30 days.",
        ),
        (
            "Earnings ≤ 7 days",
            str(earn),
            "this week",
            False,
            "Holdings reporting within a week of the review date.",
        ),
        (
            "Biggest single bet",
            big_num,
            big_sub,
            False,
            "Holdings whose prices move together count as one bet. This is the "
            "largest such bet.",
        ),
    ]
    body = "".join(
        f'<div class="rb-card rb-kpi{" alert" if alert else ""}" data-kpi="{_e(lab)}" '
        f'title="{_e(tip)}"><div class="l">{_e(lab)}</div><div class="n">{_e(num)}</div>'
        f'<div class="s">{_e(sub)}</div></div>'
        for lab, num, sub, alert, tip in tiles
    )
    return f'<div class="rb rb-kpis">{body}</div>'


def sector_strip_html(review: WeeklyReview) -> str:
    cells = "".join(
        f'<div><div class="rb-bl"><span>{_e(s)}</span><b>{_pct(w)}</b></div>'
        f"{bullet_html(w, SECTOR_SOFT, SECTOR_HARD, s)}</div>"
        for s, w in sector_weights(review)
    )
    return f'<div class="rb rb-card rb-sectors" data-strip="sectors">{cells}</div>'


# --- monitor grid + Act on -------------------------------------------------------


def _row_action(ticker: str, rows: Sequence[ActOnRow]) -> str:
    for r in rows:
        if r.subject != ticker or r.kind not in ("trim", "glide"):
            continue
        tip = _e(r.why + (f" — {r.explainer}" if r.explainer else ""))
        if r.kind == "trim":
            sh = _SHARES.search(r.headline)
            label = f"Trim {sh.group(1)} sh" if sh else "Trim"
            return f'<span class="chip trim" title="{tip}">{label}</span>'
        return f'<span class="chip glide" title="{tip}">Glide</span>'
    return ""


def _cell(on: bool, hot_text: str, calm_text: str, tip: str) -> str:
    return (
        f'<span class="cell{" hot" if on else ""}" title="{_e(tip)}">'
        f"{_e(hot_text if on else calm_text)}</span>"
    )


def _flow_tip(h: HoldingFacts) -> str:
    f = h.flow
    acc = DASH if h.rel_accumulation is None else f"{h.rel_accumulation:.2f}×"
    pc = DASH if f.put_call_oi is None else f"{f.put_call_oi:.2f}"
    return (
        f"Top holders {_points(f.inst_top_holders_change_pct, 1, True)}"
        f" · short {_pct(f.short_pct_float)} of float"
        f" ({_pct(f.short_change_pct, 1, True)})"
        f" · accumulation {acc} vs sector · put/call {pc}"
    )


def _grid_row(
    h: HoldingFacts,
    sectors: dict[str, float],
    group: Cluster | None,
    rows: Sequence[ActOnRow],
    as_of: date | None,
) -> str:
    f = h.flow
    sec_w = sectors.get(h.sector, 0.0)
    via_sector = h.weight < STOCK_SOFT and sec_w >= SECTOR_SOFT
    sector_note = (
        f'<div class="sub" title="{_e(h.sector)} is over its sector limit">'
        f"sector {_pct(sec_w, 0)}</div>"
        if via_sector
        else ""
    )
    flow = flow_deteriorating(f, h.rel_accumulation)
    flow_cell = (
        f'<span class="mu">{DASH}</span>'
        if flow is None
        else _cell(flow, "Leaving", "Steady", _flow_tip(h))
    )
    eps = f.eps_revision_30d_pct
    eps_cell = (
        f'<span class="mu">{DASH}</span>'
        if eps is None
        else _cell(
            bool(revisions_down(f)),
            f"Cut {_points(eps)}",
            _points(eps, 1, True),
            f"EPS estimates, 30-day revision. Flagged below {EPS_REVISION_FIRE_PCT:.0f}%.",
        )
    )
    nxt = f.next_earnings
    soon = bool(as_of and earnings_this_week(f, as_of))
    earn_cell = (
        f'<span class="mu">{DASH}</span>'
        if nxt is None
        else _cell(soon, f"{nxt:%b} {nxt.day}", f"{nxt:%b} {nxt.day}", "Next earnings")
    )
    trend_cell = (
        f'<span class="mu">{DASH}</span>'
        if h.below_trend is None
        else _cell(h.below_trend, "Below", "Above", "Last close vs the 200-day average")
    )
    members = group.members if group else (h.ticker,)
    share = group.book_share if group else h.weight
    group_cell = (
        f'<span class="cell hot" title="Moves with {_e(", ".join(members))}">'
        f"{len(members)} · {_pct(share, 0)}</span>"
        if len(members) > 1
        else '<span class="mu">alone</span>'
    )
    gain = h.unrealized_pct
    gain_cell = (
        f'<span class="mu">{DASH}</span>'
        if gain is None
        else f'<span class="{"up" if gain >= 0 else "dn"}">{_pct(gain, 0, True)}</span>'
    )
    rank = f'<span class="rank">#{h.rank}</span>' if h.rank else ""
    return (
        f'<tr data-row="{_e(h.ticker)}"><td>{rank}</td>'
        f'<td class="tk" title="{_e(h.sector)}">{_e(h.ticker)}</td>'
        f'<td class="r">{_pct(h.weight)}</td>'
        f"<td>{bullet_html(h.weight, STOCK_SOFT, STOCK_HARD, h.ticker)}{sector_note}</td>"
        f"<td>{spark_svg(h.trend_closes, h.trend_sma, h.below_trend)}</td>"
        f'<td class="r">{gain_cell}</td><td>{trend_cell}</td><td>{flow_cell}</td>'
        f'<td class="r">{eps_cell}</td><td>{earn_cell}</td><td>{group_cell}</td>'
        f"<td>{_row_action(h.ticker, rows)}</td></tr>"
    )


def _step_html(r: ActOnRow) -> str:
    """One decision: kind, subject, size; then where it goes and why."""
    tip = _e(r.why + (f" — {r.explainer}" if r.explainer else ""))
    money = _MONEY.search(r.headline)
    size = ""
    if r.kind == "trim":
        sh = _SHARES.search(r.headline)
        size = f"{sh.group(1)} sh" if sh else ""
        parts = [route.removeprefix("→ ").split(" (≈")[0] for route in r.routes]
        parts = [f"→ {p}" for p in parts]
        if r.weight is not None and r.hard is not None:
            parts.append(f"{r.scope} {_pct(r.weight)} over {_pct(r.hard, 0)}")
        detail = " · ".join(parts) or r.why
    else:
        tail = r.headline.split(": ", 1)[-1]
        tail = _MONEY.sub("", tail).replace("()", "").strip()
        detail = (
            f"{tail.split(',')[0]} · could fund Core" if "fund Core" in tail else tail
        )
    return (
        f'<div class="rb-act {_e(r.kind)}" data-act="{_e(r.kind)}" title="{tip}">'
        f'<div class="h"><span><span class="k {_e(r.kind)}">{_e(r.kind)}</span> '
        f"<b>{_e(r.subject)}</b> {_e(size)}</span>"
        f"<span>{_e(money.group(0) if money else '')}</span></div>"
        f'<div class="d">{_e(detail)}</div></div>'
    )


def act_on_panel_html(rows: Sequence[ActOnRow], mode: str) -> str:
    """Decisions first (trims with their routes, glides); stop-adding as chips."""
    steps = [r for r in rows if r.kind in ("trim", "glide")]
    stops = [r for r in rows if r.kind == "stop_adding"]
    items = "".join(_step_html(r) for r in steps) or (
        '<div class="mu">Nothing to trim or glide this week.</div>'
    )
    chips = "".join(
        f'<span class="chip stop" title="{_e(r.why)}">{_e(r.subject or r.headline)}</span>'
        for r in stops
    )
    stop_block = (
        f'<div class="rb-stops"><span class="rb-lbl" style="margin:0 6px 0 0">'
        f"Stop adding · {len(stops)}</span>{chips}</div>"
        if stops
        else ""
    )
    total = len(steps) + len(stops)
    return (
        f'<div class="rb rb-card rb-side" data-panel="act-on">'
        f'<div class="rb-bl"><span class="rb-lbl" data-count="{total}">Act on · {total}'
        f'</span><span class="rb-mode">{_e(mode)}</span></div>'
        f'<div class="rb-acts">{items}</div>{stop_block}</div>'
    )


def monitor_board_html(
    review: WeeklyReview, rows: Sequence[ActOnRow], mode: str
) -> str:
    """The Act-on strip, then the grid (ranked look-into first, then by weight)."""
    sectors = dict(sector_weights(review))
    groups = {c.id: c for c in review.clusters}
    try:
        as_of: date | None = date.fromisoformat(review.as_of)
    except ValueError:
        as_of = None
    order = sorted(review.holdings, key=lambda h: (h.rank or 99, -h.weight))
    head = (
        "<tr><th></th><th>Holding</th><th class='r'>Weight</th><th>vs limit</th>"
        "<th>1 year</th><th class='r'>Gain</th><th>Trend</th><th>Flow</th>"
        "<th class='r'>Estimates</th><th>Earnings</th><th>Group</th><th>Action</th></tr>"
    )
    body = "".join(
        _grid_row(h, sectors, groups.get(h.cluster_id), rows, as_of) for h in order
    )
    return (
        f"{act_on_panel_html(rows, mode)}"
        f'<div class="rb rb-card rb-grid" data-grid="holdings">'
        f"<table><thead>{head}</thead><tbody>{body}</tbody></table></div>"
    )


# --- ideas -----------------------------------------------------------------------


def _idea_why(i: IdeaShell) -> str:
    """The screen's reason without its "TICKER: LABEL." preamble."""
    return re.sub(rf"^{re.escape(i.ticker)}:\s*[A-Z_]+\.\s*", "", i.why)


def ideas_table_html(ideas: Sequence[IdeaShell]) -> str:
    if not ideas:
        return '<div class="rb mu">No screen ideas this week.</div>'
    top = max(i.composite for i in ideas) or 1.0
    rows = []
    for i in ideas:
        corr = i.max_corr_to_book_clusters
        corr_bar = (
            f'<span class="mu">{DASH}</span>'
            if corr is None
            else (
                f'<span class="rb-mini"><i style="width:{max(corr, 0) * 100:.0f}%;'
                f'background:{WARN if corr >= 0.6 else MUTED}"></i></span>{corr:.2f}'
            )
        )
        rows.append(
            f'<tr data-idea="{_e(i.ticker)}"><td class="tk">{_e(i.ticker)}</td>'
            f'<td><span class="rb-mini"><i style="width:{i.composite / top * 100:.0f}%;'
            f'background:{ACCENT}"></i></span>{i.composite:.2f}</td>'
            f'<td title="Highest correlation with a group you already hold. '
            f'Low means a genuinely different bet.">{corr_bar}</td>'
            f'<td class="mu" style="white-space:normal">{_e(_idea_why(i))}</td></tr>'
        )
    return (
        '<div class="rb rb-card" style="padding:6px 12px" data-table="ideas"><table>'
        "<thead><tr><th>Ticker</th><th>Screen score</th><th>Overlap with your book</th>"
        f"<th>Why it screened</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


# --- holding detail -----------------------------------------------------------------


def _signal_tiles(h: HoldingFacts) -> str:
    f = h.flow
    ins = f.insider_net_shares_6m
    tiles = [
        (
            "Top holders",
            _points(f.inst_top_holders_change_pct, 1, True),
            f"13F {f.inst_report_date or DASH} · {_points(f.inst_held_pct, 0)} held",
            f.inst_top_holders_change_pct is not None
            and f.inst_top_holders_change_pct < INST_CHANGE_FIRE_PCT,
            "Change in the top institutional holders' stake. Flagged below −2 pts.",
        ),
        (
            "Insiders 6m",
            DASH if ins is None else f"{ins:+,.0f}",
            "net shares",
            False,
            "Net shares insiders bought (+) or sold (−) over six months. Context only.",
        ),
        (
            "Short interest",
            _pct(f.short_pct_float),
            f"{_pct(f.short_change_pct, 1, True)} · {f.short_as_of or DASH}",
            f.short_change_pct is not None
            and f.short_pct_float is not None
            and f.short_change_pct > SHORT_CHANGE_FIRE
            and f.short_pct_float >= SHORT_FLOAT_MIN,
            "Share of float sold short and its change. Flagged when up over 15% "
            "on 3%+ of float.",
        ),
        (
            "Accumulation",
            DASH if h.rel_accumulation is None else f"{h.rel_accumulation:.2f}×",
            "vs its sector",
            h.rel_accumulation is not None and h.rel_accumulation < REL_ACC_FIRE,
            "Up-day vs down-day volume against its sector ETF. Flagged below 0.85×.",
        ),
        (
            "Estimates 30d",
            _points(f.eps_revision_30d_pct, 1, True),
            "EPS revisions",
            bool(revisions_down(f)),
            "Change in consensus EPS estimates over 30 days. Flagged below −1%.",
        ),
        (
            "Put / call",
            DASH if f.put_call_oi is None else f"{f.put_call_oi:.2f}",
            "open interest",
            False,
            "Options open interest, puts over calls. Context only.",
        ),
    ]
    return (
        '<div class="rb-sig">'
        + "".join(
            f'<div class="c{" hot" if hot else ""}" title="{_e(tip)}"'
            f'{" data-flag=fired" if hot else ""}><div class="l">{_e(lab)}</div>'
            f'<div class="v">{_e(v)}</div><div class="d">{_e(d)}</div></div>'
            for lab, v, d, hot, tip in tiles
        )
        + "</div>"
    )


_LIMIT_WORD = {"trim": "Hard limit", "stop_adding": "Soft limit", "ok": "Within limits"}


def detail_header_html(h: HoldingFacts) -> str:
    gain = h.unrealized_pct
    badge = (
        ""
        if gain is None
        else (
            f'<span class="rb-badge {"up" if gain >= 0 else "dn"}" '
            f'title="Unrealized gain in CAD" style="background:'
            f'{"rgba(15,127,87,.08)" if gain >= 0 else "rgba(210,63,69,.08)"}">'
            f'{"▲" if gain >= 0 else "▼"} {_pct(gain, 1, True)}</span>'
        )
    )
    cls = {"trim": "trim", "stop_adding": "stop"}.get(h.concentration, "")
    limit = (
        f'<span class="chip {cls}">{_LIMIT_WORD.get(h.concentration, DASH)}</span>'
        if cls
        else ""
    )
    rank = f" · #{h.rank} to research" if h.rank else ""
    return (
        f'<div class="rb rb-dh" data-detail="{_e(h.ticker)}"><span class="big">'
        f'{_e(h.ticker)}</span><span class="mu">{_e(h.sector)} · {_pct(h.weight)} of book'
        f'{rank}</span><span style="margin-left:auto">{badge} {limit}</span></div>'
    )


def detail_facts_html(h: HoldingFacts) -> str:
    """Under the chart: range, then the six money-flow signals."""
    rng = ""
    if len(h.trend_closes) >= 2:
        lo, hi = min(h.trend_closes), max(h.trend_closes)
        where = (
            ""
            if h.below_trend is None
            else (" · below" if h.below_trend else " · above") + " the 200-day"
        )
        rng = f'<div class="mu" style="font-size:12.5px">Range {lo:,.2f}–{hi:,.2f}{where}</div>'
    return (
        f'<div class="rb">{rng}<div class="rb-lbl" style="margin-top:12px">Money flow</div>'
        f"{_signal_tiles(h)}</div>"
    )


def detail_side_html(
    h: HoldingFacts,
    review: WeeklyReview,
    group: Cluster | None,
    rows: Sequence[ActOnRow],
) -> str:
    sec_w = dict(sector_weights(review)).get(h.sector, 0.0)
    members = group.members if group else (h.ticker,)
    share = group.book_share if group else h.weight
    others = [m for m in members if m != h.ticker]
    group_text = (
        f"Moves with {', '.join(others)} · {_pct(share, 0)} together"
        if others
        else f"Alone · {_pct(share, 0)} of book"
    )
    action = _row_action(h.ticker, rows) or (
        '<span class="chip stop">Stop adding</span>'
        if h.concentration != "ok"
        else '<span class="mu">Nothing this week</span>'
    )
    nxt = h.flow.next_earnings
    return (
        f'<div class="rb">'
        f'<div class="rb-lbl">Weight vs limits</div>'
        f'<div class="rb-bl"><span>{_e(h.ticker)}</span><b>{_pct(h.weight)}</b></div>'
        f"{bullet_html(h.weight, STOCK_SOFT, STOCK_HARD, h.ticker)}"
        f'<div class="rb-bl" style="margin-top:6px"><span>{_e(h.sector)}</span>'
        f"<b>{_pct(sec_w)}</b></div>{bullet_html(sec_w, SECTOR_SOFT, SECTOR_HARD, h.sector)}"
        f'<div class="rb-lbl" style="margin-top:14px" title="Share of daily moves explained '
        f'by each driver over the last 400 days.">What drives it</div>'
        f"{driver_bar_html(h.split)}"
        f'<div class="rb-lbl" style="margin-top:14px">Group</div><div>{_e(group_text)}</div>'
        f'<div class="rb-lbl" style="margin-top:14px">Action</div><div>{action}</div>'
        f'<div class="rb-lbl" style="margin-top:14px">Next earnings</div>'
        f"<div>{_e(nxt.isoformat() if nxt else DASH)}</div></div>"
    )


def trend_figure(h: HoldingFacts) -> go.Figure | None:
    """One year of weekly closes and the 200-day line, with hover."""
    closes, smas = h.trend_closes, h.trend_sma
    if len(closes) < 2 or len(smas) != len(closes):
        return None
    n = len(closes)
    x = [i - (n - 1) for i in range(n)]  # weeks relative to the review date
    colour = WARN if h.below_trend else ACCENT
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=x,
            y=list(smas),
            name="200-day",
            mode="lines",
            line={"color": MUTED, "width": 1.4, "dash": "dash"},
            hovertemplate="200-day %{y:,.2f}<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=x,
            y=list(closes),
            name="Price",
            mode="lines",
            line={"color": colour, "width": 2.2},
            hovertemplate="%{x} wk · price %{y:,.2f}<extra></extra>",
        )
    )
    fig.update_layout(
        height=240,
        margin={"l": 8, "r": 8, "t": 8, "b": 8},
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        hovermode="x unified",
        showlegend=True,
        legend={"orientation": "h", "y": 1.08, "x": 0, "font": {"size": 12}},
        font={"size": 12, "color": "#48484d"},
    )
    fig.update_xaxes(
        showgrid=False,
        zeroline=False,
        tickvals=[-52, -39, -26, -13, 0],
        ticktext=["52 wk", "39 wk", "26 wk", "13 wk", "now"],
        range=[x[0], 0.5],
    )
    fig.update_yaxes(
        showgrid=True, gridcolor="#EDF0F3", zeroline=False, tickformat=",.0f"
    )
    return fig
