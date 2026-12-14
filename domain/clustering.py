"""Return alignment and correlation clusters (ADR-070).

Pure stdlib. Returns are computed on dates common to every qualifying ticker, so
a holiday on one exchange is never forward-filled as a 0% day. Clustering is
average-linkage on distance = 1 - correlation; everything is deterministic.
"""

import math
from dataclasses import dataclass
from datetime import date
from itertools import combinations

CLUSTER_MIN_CORR = 0.6
_MIN_CORR_POINTS = 20


def aligned_returns(
    closes: dict[str, list[tuple[date, float]]], min_days: int = 60
) -> tuple[list[date], dict[str, list[float]], list[str]]:
    """Common dates, simple daily returns on consecutive common dates, dropped tickers."""
    dropped = sorted(t for t, rows in closes.items() if len(rows) < min_days + 1)
    kept = {t: dict(rows) for t, rows in closes.items() if t not in dropped}
    if not kept:
        return [], {}, dropped
    common = set.intersection(*(set(m) for m in kept.values()))
    dates = sorted(common)
    rets: dict[str, list[float]] = {}
    for ticker in sorted(kept):
        series = kept[ticker]
        out: list[float] = []
        for prev, cur in zip(dates, dates[1:], strict=False):
            p0, p1 = series[prev], series[cur]
            out.append(p1 / p0 - 1.0 if p0 else 0.0)
        rets[ticker] = out
    return dates, rets, dropped


def correlation(a: list[float], b: list[float]) -> float | None:
    """Pearson correlation; None if too short or either side is constant."""
    n = min(len(a), len(b))
    if n < _MIN_CORR_POINTS:
        return None
    a, b = a[:n], b[:n]
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va <= 1e-18 or vb <= 1e-18:
        return None
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b, strict=True))
    return max(-1.0, min(1.0, cov / math.sqrt(va * vb)))


@dataclass(frozen=True)
class Cluster:
    id: int
    members: tuple[str, ...]
    avg_corr: float | None
    book_share: float


def cluster_holdings(
    returns: dict[str, list[float]],
    weights: dict[str, float],
    min_corr: float = CLUSTER_MIN_CORR,
) -> list[Cluster]:
    """Average-linkage clusters of the book; unmeasurable holdings stand alone."""
    tickers = sorted(t for t in weights if t in returns)
    corr: dict[tuple[str, str], float | None] = {
        (a, b): correlation(returns[a], returns[b]) for a, b in combinations(tickers, 2)
    }

    def dist(a: str, b: str) -> float:
        c = corr[(a, b) if a < b else (b, a)]
        return 1.0 if c is None else 1.0 - c

    groups: list[list[str]] = [[t] for t in tickers]
    limit = 1.0 - min_corr
    while len(groups) > 1:
        best: tuple[float, int, int] | None = None
        for i, j in combinations(range(len(groups)), 2):
            pairs = [(x, y) for x in groups[i] for y in groups[j]]
            d = sum(dist(x, y) for x, y in pairs) / len(pairs)
            if best is None or d < best[0] - 1e-12:
                best = (d, i, j)
        if best is None or best[0] > limit:
            break
        _, i, j = best
        groups[i] = sorted(groups[i] + groups[j])
        del groups[j]

    groups.extend([t] for t in sorted(t for t in weights if t not in returns))

    def avg_corr(members: list[str]) -> float | None:
        vals = [
            c for a, b in combinations(members, 2) if (c := corr[(a, b)]) is not None
        ]
        return sum(vals) / len(vals) if vals else None

    built = [
        (tuple(sorted(g)), avg_corr(g), sum(weights[t] for t in g)) for g in groups
    ]
    built.sort(key=lambda x: (-x[2], x[0][0]))
    return [Cluster(i, m, c, s) for i, (m, c, s) in enumerate(built, start=1)]
