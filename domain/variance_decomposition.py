"""Sequential variance decomposition of a holding's returns.

Pure stdlib. Splits a holding's return variance into market, sector, rates,
USD and own (idiosyncratic) shares via nested OLS R-squared gains.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

MIN_OBSERVATIONS = 60
_PIVOT_REL_TOL = 1e-10

FACTOR_PROXIES: dict[str, str] = {"market": "SPY", "rates": "^TNX", "usd": "UUP"}

# GICS sector name (the taxonomy adapters/data/sector_provider.py normalizes
# to) -> standard SPDR Select Sector ETF ticker.
SECTOR_ETF: dict[str, str] = {
    "Information Technology": "XLK",
    "Financials": "XLF",
    "Health Care": "XLV",
    "Consumer Discretionary": "XLY",
    "Consumer Staples": "XLP",
    "Materials": "XLB",
    "Industrials": "XLI",
    "Energy": "XLE",
    "Utilities": "XLU",
    "Real Estate": "XLRE",
    "Communication Services": "XLC",
}


@dataclass(frozen=True)
class VarianceSplit:
    market: float
    sector: float
    rates: float
    usd: float
    own: float


def _solve(a: list[list[float]], b: list[float]) -> list[float] | None:
    """Gaussian elimination with partial pivoting; None if singular."""
    n = len(b)
    scale = max((abs(a[i][i]) for i in range(n)), default=0.0)
    if scale <= 0.0:
        return None
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) <= _PIVOT_REL_TOL * scale:
            return None
        m[col], m[piv] = m[piv], m[col]
        for r in range(col + 1, n):
            f = m[r][col] / m[col][col]
            for c in range(col, n + 1):
                m[r][c] -= f * m[col][c]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        s = m[i][n] - sum(m[i][j] * x[j] for j in range(i + 1, n))
        x[i] = s / m[i][i]
    return x


def ols_r2(y: list[float], xs: list[list[float]]) -> float | None:
    """R-squared of y on the columns of xs (with intercept).

    None if the system is singular, fewer than 60 observations, var(y) == 0,
    lengths disagree, or any input is non-finite.
    """
    n = len(y)
    if n < MIN_OBSERVATIONS or not xs or any(len(x) != n for x in xs):
        return None
    if not all(math.isfinite(v) for v in y):
        return None
    if not all(math.isfinite(v) for x in xs for v in x):
        return None
    ybar = sum(y) / n
    yc = [v - ybar for v in y]
    sst = sum(v * v for v in yc)
    if sst <= 0.0 or not math.isfinite(sst):
        return None
    cols: list[list[float]] = []
    for x in xs:
        xbar = sum(x) / n
        cols.append([v - xbar for v in x])
    k = len(cols)
    a = [
        [sum(p * q for p, q in zip(cols[i], cols[j])) for j in range(k)]
        for i in range(k)
    ]
    b = [sum(p * q for p, q in zip(cols[i], yc)) for i in range(k)]
    beta = _solve(a, b)
    if beta is None:
        return None
    ssr = 0.0
    for t in range(n):
        fit = sum(beta[i] * cols[i][t] for i in range(k))
        ssr += (yc[t] - fit) ** 2
    return min(1.0, max(0.0, 1.0 - ssr / sst))


def decompose(
    y: list[float],
    market: list[float],
    sector: list[float] | None,
    rates: list[float] | None,
    usd: list[float] | None,
) -> VarianceSplit | None:
    """Sequential split market -> sector -> rates -> usd -> own.

    Each factor's share is its R-squared gain, floored at 0. A factor passed as
    None, or one that makes the fit singular (collinear), gets 0.
    """
    base = ols_r2(y, [market])
    if base is None:
        return None
    gains = [base]
    cols = [market]
    prev = base
    for factor in (sector, rates, usd):
        gain = 0.0
        if factor is not None:
            r2 = ols_r2(y, [*cols, factor])
            if r2 is not None:
                gain = max(0.0, r2 - prev)
                cols.append(factor)
                prev = max(prev, r2)
        gains.append(gain)
    total = sum(gains)
    if total > 1.0:
        gains = [g / total for g in gains]
        total = 1.0
    own = max(0.0, 1.0 - total)
    return VarianceSplit(gains[0], gains[1], gains[2], gains[3], own)
