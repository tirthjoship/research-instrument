"""Quarterly tier review and counterfactual decision scoring.

Spec: docs/superpowers/specs/2026-12-13-position-advisor-core-design.md
sections 2.6 and 2.7. Returns are in CAD; the core benchmark for a sale is the
core ETF the proceeds would have been routed to (VOO for USD, VFV.TO for CAD).
"""

from __future__ import annotations

import re
from bisect import bisect_right
from calendar import monthrange
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from application.advisor_ledger import AdvisorLedger
from application.holdings_risk import PriceProvider
from domain.advisor import CORE_BUY, RULES_VERSION, TIER_TARGETS, Tier
from domain.advisor_review import HORIZONS, decision_excess, quarter_key, review_tiers
from domain.bootstrap import moving_block_bootstrap

FX_TICKER = "USDCAD=X"
BENCHMARK = "VOO"
_CAD_SUFFIXES = (".TO", ".V", ".NE", ".CN")
_INR_SUFFIXES = (".NS", ".BO")
_QUARTER = re.compile(r"^(\d{4})Q([1-4])$")
_ENGINE_KINDS = frozenset({"trim", "glide"})
_SOLD_ACTIONS = frozenset({"accepted", "modified"})

ToCad = Callable[[str, datetime], float]


def currency_of(ticker: str) -> str:
    """USD unless the ticker carries a Canadian (CAD) or Indian (INR) suffix."""
    upper = ticker.upper()
    if upper.endswith(_CAD_SUFFIXES):
        return "CAD"
    if upper.endswith(_INR_SUFFIXES):
        return "INR"
    return "USD"


class _Series:
    """Date-sorted price series with at-or-before lookup."""

    def __init__(self, points: list[tuple[datetime, float]]) -> None:
        pts = sorted(points, key=lambda p: p[0])
        self.dates = [p[0].date() for p in pts]
        self.values = [p[1] for p in pts]

    def at(self, d: date) -> float | None:
        i = bisect_right(self.dates, d)
        return self.values[i - 1] if i else None


def _fx_to_cad(prices: PriceProvider) -> ToCad:
    fx = _Series(prices(FX_TICKER))

    def to_cad(ticker: str, when: datetime) -> float:
        cur = currency_of(ticker)
        if cur == "CAD":
            return 1.0
        rate = fx.at(when.date()) if cur == "USD" else None
        if rate is None:
            raise ValueError(f"no CAD conversion for {ticker} on {when.date()}")
        return rate

    return to_cad


def _cad_price(series: _Series, ticker: str, d: date, to_cad: ToCad) -> float | None:
    px = series.at(d)
    if px is None:
        return None
    try:
        return px * to_cad(ticker, datetime(d.year, d.month, d.day))
    except ValueError:
        return None


def _cad_return(
    series: _Series, ticker: str, d0: date, d1: date, to_cad: ToCad
) -> float | None:
    p0 = _cad_price(series, ticker, d0, to_cad)
    p1 = _cad_price(series, ticker, d1, to_cad)
    if p0 is None or p1 is None or p0 <= 0:
        return None
    return p1 / p0 - 1


def tier_excess_series(
    snapshots: list[dict[str, Any]],
    membership: dict[str, str],
    prices: PriceProvider,
    to_cad: ToCad,
) -> dict[Tier, list[float]]:
    """Per tier, for consecutive snapshots: weight-normalised CAD return minus VOO's."""
    out: dict[Tier, list[float]] = {t: [] for t in Tier}
    snaps = sorted(snapshots, key=lambda s: str(s["as_of"]))
    cache: dict[str, _Series] = {}

    def series(ticker: str) -> _Series:
        if ticker not in cache:
            cache[ticker] = _Series(prices(ticker))
        return cache[ticker]

    for prev, nxt in zip(snaps, snaps[1:]):
        d0 = date.fromisoformat(str(prev["as_of"]))
        d1 = date.fromisoformat(str(nxt["as_of"]))
        bench = _cad_return(series(BENCHMARK), BENCHMARK, d0, d1, to_cad)
        if bench is None:
            continue
        weighted: dict[Tier, float] = {t: 0.0 for t in Tier}
        total: dict[Tier, float] = {t: 0.0 for t in Tier}
        for ticker, w in dict(prev.get("weights", {})).items():
            tier_name = membership.get(ticker)
            if tier_name is None or w <= 0:
                continue
            ret = _cad_return(series(ticker), ticker, d0, d1, to_cad)
            if ret is None:
                continue
            tier = Tier(tier_name)
            weighted[tier] += w * ret
            total[tier] += w
        for tier in Tier:
            if total[tier] > 0:
                out[tier].append(weighted[tier] / total[tier] - bench)
    return out


def _quarter_bounds(quarter: str) -> tuple[date, date]:
    m = _QUARTER.match(quarter)
    if not m:
        raise ValueError(f"quarter must look like 2026Q1, got {quarter!r}")
    year, q = int(m.group(1)), int(m.group(2))
    last_month = 3 * q
    return (
        date(year, last_month - 2, 1),
        date(year, last_month, monthrange(year, last_month)[1]),
    )


def run_quarterly_review(
    ledger: AdvisorLedger,
    prices: PriceProvider,
    quarter: str,
    today: date | None = None,
) -> dict[str, float]:
    """Append one tier_reviews row for a finished quarter; return the new targets."""
    _, end = _quarter_bounds(quarter)
    if (today or date.today()) <= end:
        raise ValueError(f"quarter {quarter} has not ended yet (ends {end})")
    reviews = ledger.read("tier_reviews")
    if any(r["key"] == quarter for r in reviews):
        raise ValueError(f"quarter {quarter} already reviewed")
    current = {t: TIER_TARGETS[t] for t in Tier}
    if reviews:
        current = {Tier(k): float(v) for k, v in reviews[-1]["targets"].items()}

    to_cad = _fx_to_cad(prices)
    snaps_by_q: dict[str, list[dict[str, Any]]] = {}
    for s in ledger.read("book_snapshots"):
        qk = quarter_key(date.fromisoformat(str(s["as_of"])))
        if qk <= quarter:
            snaps_by_q.setdefault(qk, []).append(s)
    members = {str(r["key"]): r for r in ledger.read("tier_membership")}

    excess: dict[Tier, list[float]] = {t: [] for t in Tier}
    quarters: dict[Tier, int] = {t: 0 for t in Tier}
    for qk in sorted(snaps_by_q):
        row = members.get(qk)
        if row is None:
            continue
        per_q = tier_excess_series(snaps_by_q[qk], dict(row["tiers"]), prices, to_cad)
        for tier, vals in per_q.items():
            if vals:
                excess[tier].extend(vals)
                quarters[tier] += 1

    new = review_tiers(excess, quarters, current)
    means = {t.value: sum(v) / len(v) for t, v in excess.items() if v}
    ci_lows: dict[str, float | None] = {}
    for t, v in excess.items():
        if v:
            low = moving_block_bootstrap(v)["ci_low"]
            ci_lows[t.value] = low if isinstance(low, float) else None
    targets = {t.value: x for t, x in new.items()}
    ledger.append(
        "tier_reviews",
        [
            {
                "key": quarter,
                "targets": targets,
                "excess_means": means,
                "ci_lows": ci_lows,
                "rules_version": RULES_VERSION,
            }
        ],
    )
    return targets


@dataclass(frozen=True)
class ScoreReport:
    written: int
    skipped: int  # rows not scorable (out-of-scope currency)


def _score_row(
    advice_key: str,
    who: str,
    on: date,
    sold: bool,
    ticker: str,
    horizon: int,
    today: date,
    prices: PriceProvider,
    to_cad: ToCad,
    cache: dict[str, _Series],
) -> dict[str, Any] | None:
    def series(t: str) -> _Series:
        if t not in cache:
            cache[t] = _Series(prices(t))
        return cache[t]

    stock = series(ticker)
    after = [d for d in stock.dates if on < d <= today]
    if len(after) < horizon:
        return None
    end = after[horizon - 1]
    core = CORE_BUY[currency_of(ticker)]
    stock_ret = _cad_return(stock, ticker, on, end, to_cad)
    core_ret = _cad_return(series(core), core, on, end, to_cad)
    if stock_ret is None or core_ret is None:
        return None
    return {
        "key": f"{advice_key}|{who}|{horizon}",
        "advice_key": advice_key,
        "who": who,
        "horizon": horizon,
        "date": on.isoformat(),
        "end_date": end.isoformat(),
        "ticker": ticker,
        "sold": sold,
        "stock_ret": stock_ret,
        "core_ret": core_ret,
        "excess": decision_excess(sold, stock_ret, core_ret),
        "rules_version": RULES_VERSION,
    }


def score_decisions_report(
    ledger: AdvisorLedger, prices: PriceProvider, today: date
) -> ScoreReport:
    advice = {str(r["key"]): r for r in ledger.read("advice")}
    done = {str(r["key"]) for r in ledger.read("decision_scores")}
    to_cad = _fx_to_cad(prices)
    cache: dict[str, _Series] = {}
    # (advice_key, who, date, sold, ticker)
    jobs: list[tuple[str, str, date, bool, str]] = []
    for key, a in advice.items():
        if a.get("kind") in _ENGINE_KINDS and a.get("ticker"):
            jobs.append(
                (
                    key,
                    "engine",
                    date.fromisoformat(str(a["as_of"])),
                    True,
                    str(a["ticker"]),
                )
            )
    for d in ledger.read("decisions"):
        src = advice.get(str(d["advice_key"]))
        if src is None or not src.get("ticker"):
            continue
        sold = str(d["action"]) in _SOLD_ACTIONS
        jobs.append(
            (
                str(d["advice_key"]),
                "owner",
                date.fromisoformat(str(d["date"])),
                sold,
                str(src["ticker"]),
            )
        )
    rows: list[dict[str, Any]] = []
    skipped = 0
    for key, who, on, sold, ticker in jobs:
        if currency_of(ticker) == "INR":
            skipped += 1
            continue
        for h in HORIZONS:
            if f"{key}|{who}|{h}" in done:
                continue
            row = _score_row(
                key, who, on, sold, ticker, h, today, prices, to_cad, cache
            )
            if row is not None:
                rows.append(row)
    written = ledger.append("decision_scores", rows) if rows else 0
    return ScoreReport(written=written, skipped=skipped)


def score_decisions(ledger: AdvisorLedger, prices: PriceProvider, today: date) -> int:
    """Append score rows for every decision/advice item whose horizon has elapsed."""
    return score_decisions_report(ledger, prices, today).written
