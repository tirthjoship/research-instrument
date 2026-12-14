"""Weekly review: per-holding research facts, clusters, Look-into ranking, ideas.

Composes the pure domain modules (stake, clustering, variance decomposition,
money flow) over the bars and flow-facts ports. Missing data is None, never a
flag. Output is deterministic and serialises to ``weekly_review.json``.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from domain.advisor import AdviceItem
from domain.clustering import Cluster, aligned_returns, cluster_holdings, correlation
from domain.money_flow import (
    FlowFacts,
    accumulation_ratio,
    earnings_this_week,
    facts_empty,
    flow_deteriorating,
    relative_accumulation,
    revisions_down,
)
from domain.ports import DailyBar, DailyBarsPort, FlowFactsPort
from domain.stake import STAKE_RULES_VERSION, HoldingSignals, rank_look_into, stake
from domain.ticker_currency import currency_of
from domain.trend_rules import above_trend, sma, trend_path
from domain.variance_decomposition import (
    FACTOR_PROXIES,
    SECTOR_ETF,
    VarianceSplit,
    decompose,
)

BAR_WINDOW_DAYS = 400  # analytics window (clusters, drivers, trend, flow)
# Fetched for the card chart only: a year of weekly points needs 200 trading
# days of SMA history in front of 252 more. Analytics still see BAR_WINDOW_DAYS.
CHART_WINDOW_DAYS = 700
TREND_WINDOW = 200
LOOK_INTO_N = 5
IDEAS_N = 5
FX_TICKER = "USDCAD=X"
IDEA_TIE = 0.05
_CLOSE_KINDS = ("trim", "stop_adding")

_FLOW_DATES = ("inst_report_date", "short_as_of", "next_earnings", "facts_as_of")


@dataclass(frozen=True)
class HoldingFacts:
    ticker: str
    weight: float
    sector: str
    cluster_id: int
    below_trend: bool | None
    unrealized_pct: float | None
    split: VarianceSplit | None
    flow: FlowFacts
    rel_accumulation: float | None
    concentration: str  # trim | stop_adding | ok
    stake: float
    rank: int | None
    # Weekly closes for the card's chart and their 200-day SMA (drawing only).
    trend_closes: tuple[float, ...] = ()
    trend_sma: tuple[float, ...] = ()


@dataclass(frozen=True)
class IdeaShell:
    ticker: str
    composite: float
    why: str
    max_corr_to_book_clusters: float | None


@dataclass(frozen=True)
class WeeklyReview:
    as_of: str
    rules_version: str
    regime: str
    holdings: tuple[HoldingFacts, ...]
    clusters: tuple[Cluster, ...]
    look_into: tuple[str, ...]
    ideas: tuple[IdeaShell, ...]
    preview_advice: tuple[dict[str, object], ...]
    data_gaps: tuple[str, ...]
    metrics: dict[str, float]


def _fx_to_cad(
    ticker: str, series: dict[str, list[tuple[date, float]]]
) -> float | None:
    """Price-to-CAD rate: 1.0 for CAD names, last USDCAD close for USD names."""
    ccy = currency_of(ticker)
    if ccy == "CAD":
        return 1.0
    if ccy == "USD" and series.get(FX_TICKER):
        return series[FX_TICKER][-1][1]
    return None


def _concentration(
    item_rows: list[AdviceItem], sectors: dict[str, str]
) -> dict[str, str]:
    """trim beats stop_adding; sector items mark every holding in that sector."""
    out: dict[str, str] = {}

    def mark(t: str, kind: str) -> None:
        if out.get(t) != "trim":
            out[t] = kind

    for it in item_rows:
        if it.kind not in _CLOSE_KINDS:
            continue
        if it.ticker:
            mark(it.ticker, it.kind)
        elif it.sector:
            for t, s in sectors.items():
                if s == it.sector:
                    mark(t, it.kind)
    return out


class WeeklyReviewUseCase:
    def __init__(
        self,
        bars: DailyBarsPort,
        facts: FlowFactsPort,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._bars = bars
        self._facts = facts
        self._clock = clock

    def run(
        self,
        weights: dict[str, float],
        sectors: dict[str, str],
        positions: dict[str, tuple[float, float]],
        preview_advice: list[AdviceItem],
        screen_candidates: list[dict[str, Any]],
        regime: str,
        as_of: date,
    ) -> WeeklyReview:
        metrics: dict[str, float] = {}
        held = sorted(weights)
        cands = sorted(
            (c for c in screen_candidates if c["ticker"] not in weights),
            key=lambda c: (-float(c["composite"]), str(c["ticker"])),
        )[:IDEAS_N]
        cand_tickers = [str(c["ticker"]) for c in cands]
        etfs = sorted({SECTOR_ETF[s] for s in sectors.values() if s in SECTOR_ETF})
        want = sorted(
            {*held, *FACTOR_PROXIES.values(), *etfs, *cand_tickers, FX_TICKER}
        )

        t0 = self._clock()
        got = self._bars.daily_bars(
            want, as_of - timedelta(days=CHART_WINDOW_DAYS), as_of
        )
        metrics["bars_s"] = self._clock() - t0
        metrics["bars_tickers"] = float(len(got))

        t0 = self._clock()
        flows = {t: self._facts.flow_facts(t, as_of) for t in held}
        metrics["facts_s"] = self._clock() - t0
        metrics["facts_tickers"] = float(len(flows))
        # Holdings whose every flow fact came back None: makes throttling visible.
        metrics["facts_unavailable"] = float(
            sum(1 for f in flows.values() if facts_empty(f))
        )

        t0 = self._clock()
        review = self._analyse(
            weights,
            sectors,
            positions,
            preview_advice,
            cands,
            regime,
            as_of,
            got,
            flows,
        )
        metrics["analytics_s"] = self._clock() - t0
        return WeeklyReview(**{**review.__dict__, "metrics": metrics})

    def _analyse(
        self,
        weights: dict[str, float],
        sectors: dict[str, str],
        positions: dict[str, tuple[float, float]],
        preview_advice: list[AdviceItem],
        cands: list[dict[str, Any]],
        regime: str,
        as_of: date,
        got: dict[str, list[DailyBar]],
        flows: dict[str, FlowFacts],
    ) -> WeeklyReview:
        held = sorted(weights)
        # Safety net: never use a bar dated after as_of.
        got = {t: [b for b in rows if b.day <= as_of] for t, rows in got.items()}
        # The chart's longer history, then the analytics window everything else uses.
        chart = {
            t: [b.close for b in sorted(rows, key=lambda b: b.day)]
            for t, rows in got.items()
        }
        start = as_of - timedelta(days=BAR_WINDOW_DAYS)
        got = {t: [b for b in rows if b.day >= start] for t, rows in got.items()}
        got = {t: rows for t, rows in got.items() if rows}
        series = {
            t: [(b.day, b.close) for b in sorted(rows, key=lambda b: b.day)]
            for t, rows in got.items()
        }
        data_gaps = tuple(t for t in held if t not in series)
        conc = _concentration(preview_advice, sectors)

        _, rets, _ = aligned_returns({t: series[t] for t in held if t in series})
        clusters = cluster_holdings(rets, weights)
        cluster_of = {m: c.id for c in clusters for m in c.members}

        facts: list[HoldingFacts] = []
        signals: dict[str, HoldingSignals] = {}
        for t in held:
            sector = sectors.get(t, "Unknown")
            etf = SECTOR_ETF.get(sector)
            rows = series.get(t, [])
            closes = [c for _, c in rows]
            below: bool | None = None
            unreal: float | None = None
            if len(closes) >= TREND_WINDOW:
                below = not above_trend(closes[-1], sma(closes, TREND_WINDOW))
            path = tuple(
                tuple(round(x, 4) for x in part)
                for part in trend_path(chart.get(t, []), TREND_WINDOW)
            )
            pos = positions.get(t)
            fx = _fx_to_cad(t, series)
            if closes and pos is not None and pos[1] > 0 and fx is not None:
                unreal = pos[0] * closes[-1] * fx / pos[1] - 1.0
            disposition = (
                None if below is None or unreal is None else (below and unreal < 0)
            )
            f = flows[t]
            rel = relative_accumulation(
                self._acc(got.get(t)), self._acc(got.get(etf)) if etf else None
            )
            near = conc.get(t, "ok") != "ok"
            sig = HoldingSignals(
                t,
                weights[t],
                below,
                disposition,
                flow_deteriorating(f, rel),
                revisions_down(f),
                earnings_this_week(f, as_of),
                near,
            )
            signals[t] = sig
            facts.append(
                HoldingFacts(
                    ticker=t,
                    weight=weights[t],
                    sector=sector,
                    cluster_id=cluster_of[t],
                    below_trend=below,
                    unrealized_pct=unreal,
                    split=self._split(t, etf, series),
                    flow=f,
                    rel_accumulation=rel,
                    concentration=conc.get(t, "ok"),
                    stake=stake(sig),
                    rank=None,
                    trend_closes=path[0],
                    trend_sma=path[1],
                )
            )
        top = rank_look_into(list(signals.values()), LOOK_INTO_N)
        rank_of = {t: i for i, (t, _) in enumerate(top, start=1)}
        ordered = sorted(
            (
                HoldingFacts(**{**h.__dict__, "rank": rank_of.get(h.ticker)})
                for h in facts
            ),
            key=lambda h: (-h.weight, h.ticker),
        )
        return WeeklyReview(
            as_of=as_of.isoformat(),
            rules_version=STAKE_RULES_VERSION,
            regime=regime,
            holdings=tuple(ordered),
            clusters=tuple(clusters),
            look_into=tuple(t for t, _ in top),
            ideas=tuple(self._ideas(cands, clusters, series)),
            preview_advice=tuple(i.to_row() for i in preview_advice),
            data_gaps=data_gaps,
            metrics={},
        )

    @staticmethod
    def _acc(rows: list[DailyBar] | None) -> float | None:
        if not rows:
            return None
        rows = sorted(rows, key=lambda b: b.day)
        return accumulation_ratio([b.close for b in rows], [b.volume for b in rows])

    @staticmethod
    def _split(
        t: str, etf: str | None, series: dict[str, list[tuple[date, float]]]
    ) -> VarianceSplit | None:
        names = [
            t,
            FACTOR_PROXIES["market"],
            FACTOR_PROXIES["rates"],
            FACTOR_PROXIES["usd"],
        ]
        if etf:
            names.append(etf)
        sub = {n: series[n] for n in dict.fromkeys(names) if n in series}
        if t not in sub or FACTOR_PROXIES["market"] not in sub:
            return None
        dates, rets, _ = aligned_returns(sub)
        mk = FACTOR_PROXIES["market"]
        if t not in rets or mk not in rets:
            return None
        tnx = FACTOR_PROXIES["rates"]
        rates: list[float] | None = None
        if tnx in rets:
            lvl = dict(series[tnx])
            rates = [lvl[b] - lvl[a] for a, b in zip(dates, dates[1:], strict=False)]
        return decompose(
            rets[t],
            rets[mk],
            rets.get(etf) if etf else None,
            rates,
            rets.get(FACTOR_PROXIES["usd"]),
        )

    @staticmethod
    def _ideas(
        cands: list[dict[str, Any]],
        clusters: list[Cluster],
        series: dict[str, list[tuple[date, float]]],
    ) -> list[IdeaShell]:
        big = sorted(clusters, key=lambda c: (-c.book_share, c.id))[:2]
        members = sorted({m for c in big for m in c.members if m in series})
        out: list[IdeaShell] = []
        for c in cands:
            t = str(c["ticker"])
            mx: float | None = None
            if t in series and members:
                _, rets, _ = aligned_returns({n: series[n] for n in [t, *members]})
                vals = [
                    v
                    for m in members
                    if t in rets
                    and m in rets
                    and (v := correlation(rets[t], rets[m])) is not None
                ]
                mx = max(vals) if vals else None
            out.append(IdeaShell(t, float(c["composite"]), str(c.get("why", "")), mx))
        return _order_ideas(out)


def _order_ideas(ideas: list[IdeaShell]) -> list[IdeaShell]:
    """Composite desc; within 0.05 of the group leader, lower max-corr first."""
    pool = sorted(ideas, key=lambda i: (-i.composite, i.ticker))
    out: list[IdeaShell] = []
    while pool:
        lead = pool[0].composite
        grp = [i for i in pool if lead - i.composite <= IDEA_TIE]
        grp.sort(
            key=lambda i: (
                1 if i.max_corr_to_book_clusters is None else 0,
                i.max_corr_to_book_clusters or 0.0,
                -i.composite,
                i.ticker,
            )
        )
        out.append(grp[0])
        pool.remove(grp[0])
    return out


def _flow_to_dict(f: FlowFacts) -> dict[str, Any]:
    d: dict[str, Any] = dict(f.__dict__)
    for k in _FLOW_DATES:
        if d[k] is not None:
            d[k] = d[k].isoformat()
    return d


def _flow_from_dict(d: dict[str, Any]) -> FlowFacts:
    kw = dict(d)
    for k in _FLOW_DATES:
        if kw.get(k) is not None:
            kw[k] = date.fromisoformat(kw[k])
    return FlowFacts(**kw)


def review_to_dict(r: WeeklyReview) -> dict[str, Any]:
    return {
        "as_of": r.as_of,
        "rules_version": r.rules_version,
        "regime": r.regime,
        "holdings": [
            {
                **{k: v for k, v in h.__dict__.items() if k not in ("split", "flow")},
                "split": None if h.split is None else dict(h.split.__dict__),
                "flow": _flow_to_dict(h.flow),
                "trend_closes": list(h.trend_closes),
                "trend_sma": list(h.trend_sma),
            }
            for h in r.holdings
        ],
        "clusters": [{**c.__dict__, "members": list(c.members)} for c in r.clusters],
        "look_into": list(r.look_into),
        "ideas": [i.__dict__ for i in r.ideas],
        "preview_advice": [dict(x) for x in r.preview_advice],
        "data_gaps": list(r.data_gaps),
        "metrics": dict(r.metrics),
    }


def review_from_dict(d: dict[str, Any]) -> WeeklyReview:
    holdings = tuple(
        HoldingFacts(
            **{
                **{k: v for k, v in h.items() if k not in ("split", "flow")},
                "split": None if h["split"] is None else VarianceSplit(**h["split"]),
                "flow": _flow_from_dict(h["flow"]),
                "trend_closes": tuple(h.get("trend_closes", ())),
                "trend_sma": tuple(h.get("trend_sma", ())),
            }
        )
        for h in d["holdings"]
    )
    return WeeklyReview(
        as_of=d["as_of"],
        rules_version=d["rules_version"],
        regime=d["regime"],
        holdings=holdings,
        clusters=tuple(
            Cluster(c["id"], tuple(c["members"]), c["avg_corr"], c["book_share"])
            for c in d["clusters"]
        ),
        look_into=tuple(d["look_into"]),
        ideas=tuple(IdeaShell(**i) for i in d["ideas"]),
        preview_advice=tuple(d["preview_advice"]),
        data_gaps=tuple(d["data_gaps"]),
        metrics=dict(d["metrics"]),
    )
