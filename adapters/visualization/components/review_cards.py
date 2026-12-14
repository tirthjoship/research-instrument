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
from domain.money_flow import FlowFacts, flow_deteriorating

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


def _split_lines(h: HoldingFacts) -> list[str]:
    s = h.split
    if s is None:
        return [NA]
    return [
        f"Market {_pct(s.market)} · Sector {_pct(s.sector)} · Rates {_pct(s.rates)}"
        f" · USD {_pct(s.usd)} · Own {_pct(s.own)}"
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
    """One Look-into card: cluster, drivers, money flow, trend, concentration."""
    rank = f"#{h.rank} · " if h.rank is not None else ""
    head = (
        f'<div style="display:flex;align-items:baseline;gap:10px">'
        f'<span style="font-family:Fraunces,serif;font-weight:800;font-size:16px">'
        f"{_e(h.ticker)}</span>"
        f'<span style="font-size:12px;color:#5b7178">{_e(rank)}{_pct(h.weight, 1)} of book'
        f" · {_e(h.sector or NA)}</span></div>"
    )
    sections = (
        _section("Your cluster", _cluster_lines(h, cluster, cluster_names))
        + _section("What drives it", _split_lines(h))
        + _section("Money flow", _flow_lines(h.flow, h.rel_accumulation))
        + _section("Trend and position", _trend_lines(h))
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
