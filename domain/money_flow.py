"""Money-flow facts for the weekly review (ADR-070). Stdlib only, pure functions.

A missing fact is None and is never a flag.
"""

import math
from dataclasses import dataclass, fields
from datetime import date

INST_CHANGE_FIRE_PCT = -2.0
SHORT_CHANGE_FIRE = 0.15
SHORT_FLOAT_MIN = 0.03
REL_ACC_FIRE = 0.85
EPS_REVISION_FIRE_PCT = -1.0
EARNINGS_WINDOW_DAYS = 7


@dataclass(frozen=True)
class FlowFacts:
    """Per-ticker flow facts; every field optional and individually dated.

    Units: ``inst_held_pct``, ``inst_top_holders_change_pct`` and
    ``eps_revision_30d_pct`` are percent points (-2.0 means -2%).
    ``short_pct_float`` and ``short_change_pct`` are fractions
    (0.15 means 15%, 0.03 means 3%).
    """

    ticker: str
    facts_as_of: date
    inst_held_pct: float | None = None
    inst_top_holders_change_pct: float | None = None
    inst_report_date: date | None = None
    insider_net_shares_6m: float | None = None
    short_pct_float: float | None = None
    short_change_pct: float | None = None
    short_as_of: date | None = None
    put_call_oi: float | None = None
    eps_revision_30d_pct: float | None = None
    next_earnings: date | None = None


def facts_empty(facts: FlowFacts) -> bool:
    """True when every optional fact is None (throttled or unknown ticker)."""
    return all(
        getattr(facts, f.name) is None
        for f in fields(facts)
        if f.name not in ("ticker", "facts_as_of")
    )


def accumulation_ratio(
    closes: list[float], volumes: list[float], lookback: int = 63
) -> float | None:
    """Volume on up days over volume on down days across the last ``lookback`` returns.

    Unchanged closes count as neither. None on too few points, mismatched
    lengths, non-finite inputs, or no down volume.
    """
    if len(closes) != len(volumes) or lookback < 1 or len(closes) < lookback + 1:
        return None
    c = closes[-(lookback + 1) :]
    v = volumes[-lookback:]
    if not all(math.isfinite(x) for x in c) or not all(math.isfinite(x) for x in v):
        return None
    up = down = 0.0
    for i in range(lookback):
        if c[i + 1] > c[i]:
            up += v[i]
        elif c[i + 1] < c[i]:
            down += v[i]
    if down <= 0.0:
        return None
    return up / down


def relative_accumulation(stock: float | None, sector: float | None) -> float | None:
    if stock is None or sector is None or sector == 0.0:
        return None
    if not (math.isfinite(stock) and math.isfinite(sector)):
        return None
    return stock / sector


def flow_deteriorating(f: FlowFacts, rel_acc: float | None) -> bool | None:
    inputs = (
        f.inst_top_holders_change_pct,
        f.short_change_pct,
        f.short_pct_float,
        rel_acc,
    )
    if all(x is None for x in inputs):
        return None
    inst = f.inst_top_holders_change_pct
    if inst is not None and inst < INST_CHANGE_FIRE_PCT:
        return True
    if (
        f.short_change_pct is not None
        and f.short_pct_float is not None
        and f.short_change_pct > SHORT_CHANGE_FIRE
        and f.short_pct_float >= SHORT_FLOAT_MIN
    ):
        return True
    return rel_acc is not None and rel_acc < REL_ACC_FIRE


def revisions_down(f: FlowFacts) -> bool | None:
    if f.eps_revision_30d_pct is None:
        return None
    return f.eps_revision_30d_pct < EPS_REVISION_FIRE_PCT


def earnings_this_week(f: FlowFacts, as_of: date) -> bool | None:
    if f.next_earnings is None:
        return None
    return abs((f.next_earnings - as_of).days) <= EARNINGS_WINDOW_DAYS
