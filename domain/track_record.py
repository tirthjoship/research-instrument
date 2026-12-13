"""Track record scoring rules, locked by ADR-068. Pure and stdlib only.

Every value written to the track record comes from these functions. Changing a
rule here requires a new ADR and a new RULES_VERSION, never an edit in place."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any

from domain.bootstrap import moving_block_bootstrap

LOCK_DATE = date(2026, 12, 15)
RULES_VERSION = "ADR-068-v1"
TOP_N = 10
HORIZONS: tuple[int, ...] = (21, 63)
MAX_COMMIT_LAG_DAYS = 3
BENCHMARKS: dict[str, str] = {"us": "SPY", "ca": "XIU.TO", "in": "NIFTYBEES.NS"}
COST_BPS: dict[str, float] = {"us": 10.0, "ca": 10.0, "in": 30.0}

Series = list[tuple[datetime, float]]


def phase_for(as_of: str) -> str:
    return "forward" if date.fromisoformat(as_of) >= LOCK_DATE else "backfill"


@dataclass(frozen=True)
class SnapshotRecord:
    market: str
    as_of: str
    abstained: bool
    regime: str
    tickers: tuple[str, ...]
    commit_sha: str
    committed_at: str
    on_time: bool
    phase: str
    rules_version: str = RULES_VERSION

    def key(self) -> str:
        return f"{self.market}|{self.as_of}"

    def to_row(self) -> dict[str, Any]:
        row = asdict(self)
        row["tickers"] = list(self.tickers)
        row["key"] = self.key()
        return row

    @staticmethod
    def from_row(row: dict[str, Any]) -> SnapshotRecord:
        return SnapshotRecord(
            market=str(row["market"]),
            as_of=str(row["as_of"]),
            abstained=bool(row["abstained"]),
            regime=str(row["regime"]),
            tickers=tuple(str(t) for t in row["tickers"]),
            commit_sha=str(row["commit_sha"]),
            committed_at=str(row["committed_at"]),
            on_time=bool(row["on_time"]),
            phase=str(row["phase"]),
            rules_version=str(row.get("rules_version", RULES_VERSION)),
        )


def snapshot_record(
    payload: dict[str, Any], market: str, commit_sha: str, committed_at: str
) -> SnapshotRecord:
    as_of = str(payload["as_of"])
    abstained = bool(payload.get("abstained", False))
    candidates = list(payload.get("candidates") or [])
    ranked = sorted(candidates, key=lambda c: float(c["composite"]), reverse=True)
    tickers = () if abstained else tuple(str(c["ticker"]) for c in ranked[:TOP_N])
    lag = (datetime.fromisoformat(committed_at).date() - date.fromisoformat(as_of)).days
    return SnapshotRecord(
        market=market,
        as_of=as_of,
        abstained=abstained,
        regime=str(payload.get("regime", "NEUTRAL")),
        tickers=tickers,
        commit_sha=commit_sha,
        committed_at=committed_at,
        on_time=0 <= lag <= MAX_COMMIT_LAG_DAYS,
        phase=phase_for(as_of),
    )


def first_session_after(series: Series, as_of: str) -> int | None:
    d = date.fromisoformat(as_of)
    for i, (t, _) in enumerate(series):
        if t.date() > d:
            return i
    return None


def close_on_or_before(series: Series, when: date) -> float | None:
    out: float | None = None
    for t, c in series:
        if t.date() <= when:
            out = c
        else:
            break
    return out


@dataclass(frozen=True)
class PickOutcome:
    market: str
    as_of: str
    ticker: str
    horizon: int
    entry_date: str
    exit_date: str
    ret: float
    bench_ret: float
    excess: float
    phase: str
    rules_version: str = RULES_VERSION

    def to_row(self) -> dict[str, Any]:
        row = asdict(self)
        row["key"] = f"{self.market}|{self.as_of}|{self.ticker}|{self.horizon}"
        return row


def score_pick(
    snap: SnapshotRecord, ticker: str, horizon: int, series: Series, bench: Series
) -> PickOutcome | None:
    """None when the pick is not yet due or a price is missing."""
    i = first_session_after(series, snap.as_of)
    if i is None or i + horizon >= len(series):
        return None
    entry_t, entry_p = series[i]
    exit_t, exit_p = series[i + horizon]
    b0 = close_on_or_before(bench, entry_t.date())
    b1 = close_on_or_before(bench, exit_t.date())
    if entry_p <= 0 or b0 is None or b1 is None or b0 <= 0:
        return None
    ret = exit_p / entry_p - 1.0
    bench_ret = b1 / b0 - 1.0
    return PickOutcome(
        market=snap.market,
        as_of=snap.as_of,
        ticker=ticker,
        horizon=horizon,
        entry_date=entry_t.date().isoformat(),
        exit_date=exit_t.date().isoformat(),
        ret=round(ret, 6),
        bench_ret=round(bench_ret, 6),
        excess=round(ret - bench_ret, 6),
        phase=snap.phase,
    )


def rebalance_points(snaps: list[SnapshotRecord]) -> list[SnapshotRecord]:
    """First on-time snapshot of each calendar month, ascending."""
    firsts: dict[str, SnapshotRecord] = {}
    for s in sorted(snaps, key=lambda x: x.as_of):
        if s.on_time:
            firsts.setdefault(s.as_of[:7], s)
    return [firsts[k] for k in sorted(firsts)]


@dataclass(frozen=True)
class MonthResult:
    market: str
    month: str
    start_date: str
    end_date: str
    abstained: bool
    n_held: int
    gross: float
    cost: float
    net: float
    bench_ret: float
    excess: float
    turnover: float
    phase: str
    rules_version: str = RULES_VERSION

    def to_row(self) -> dict[str, Any]:
        row = asdict(self)
        row["key"] = f"{self.market}|{self.month}"
        return row


def month_result(
    prev: tuple[str, ...],
    snap: SnapshotRecord,
    next_snap: SnapshotRecord,
    prices: dict[str, Series],
    bench: Series,
    cost_bps: float,
) -> MonthResult | None:
    """One paper month from snap's entry to next_snap's entry. None when the
    month is not complete yet or no held name has prices."""
    i0 = first_session_after(bench, snap.as_of)
    i1 = first_session_after(bench, next_snap.as_of)
    if i0 is None or i1 is None or bench[i0][1] <= 0:
        return None
    start = bench[i0][0].date()
    end = bench[i1][0].date()
    bench_ret = bench[i1][1] / bench[i0][1] - 1.0
    held = () if snap.abstained else snap.tickers
    sold = len(set(prev) - set(held))
    bought = len(set(held) - set(prev))
    turnover = (sold + bought) / TOP_N
    cost = turnover * cost_bps / 10_000
    n_held = 0
    if not held:
        gross = bench_ret
    else:
        rets: list[float] = []
        for t in held:
            s = prices.get(t, [])
            p0 = close_on_or_before(s, start)
            p1 = close_on_or_before(s, end)
            if p0 is None or p1 is None or p0 <= 0:
                continue
            rets.append(p1 / p0 - 1.0)
        if not rets:
            return None
        gross = sum(rets) / len(rets)
        n_held = len(rets)
    net = gross - cost
    return MonthResult(
        market=snap.market,
        month=snap.as_of[:7],
        start_date=start.isoformat(),
        end_date=end.isoformat(),
        abstained=snap.abstained,
        n_held=n_held,
        gross=round(gross, 6),
        cost=round(cost, 6),
        net=round(net, 6),
        bench_ret=round(bench_ret, 6),
        excess=round(net - bench_ret, 6),
        turnover=round(turnover, 4),
        phase=snap.phase,
    )


def max_drawdown(returns: list[float]) -> float:
    value = peak = 1.0
    worst = 0.0
    for r in returns:
        value *= 1.0 + r
        peak = max(peak, value)
        worst = min(worst, value / peak - 1.0)
    return worst


def summarize(
    months: list[dict[str, Any]], picks: list[dict[str, Any]], phase: str
) -> dict[str, Any]:
    ms = sorted(
        (m for m in months if m["phase"] == phase), key=lambda m: str(m["month"])
    )
    excess = [float(m["excess"]) for m in ms]
    boot = moving_block_bootstrap(excess) if len(excess) >= 2 else None

    def hit(h: int) -> tuple[float | None, int]:
        xs = [
            float(p["excess"])
            for p in picks
            if p["phase"] == phase and int(p["horizon"]) == h
        ]
        return (sum(1 for x in xs if x > 0) / len(xs) if xs else None), len(xs)

    h21, n21 = hit(21)
    h63, n63 = hit(63)
    return {
        "phase": phase,
        "n_months": len(ms),
        "mean_excess": sum(excess) / len(excess) if excess else None,
        "ci_low": boot["ci_low"] if boot else None,
        "ci_high": boot["ci_high"] if boot else None,
        "max_dd_net": max_drawdown([float(m["net"]) for m in ms]) if ms else None,
        "max_dd_bench": (
            max_drawdown([float(m["bench_ret"]) for m in ms]) if ms else None
        ),
        "hit_rate_21": h21,
        "n_picks_21": n21,
        "hit_rate_63": h63,
        "n_picks_63": n63,
    }
