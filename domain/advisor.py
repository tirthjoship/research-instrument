"""Deterministic position-advisor rules (ADR-069). Stdlib only."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

RULES_VERSION = "advisor-v1"
STOCK_SOFT = 0.10
STOCK_HARD = 0.20
SECTOR_SOFT = 0.20
SECTOR_HARD = 0.35
TRIM_FRACTION = 1 / 3
MOONSHOT_MAX = 0.20
MOONSHOT_NAME_MAX = 0.03
ACCOUNT_ORDER: tuple[str, ...] = ("RRSP", "TFSA", "FHSA", "Non-registered")
REGISTERED_ACCOUNTS: frozenset[str] = frozenset({"rrsp", "tfsa", "fhsa"})
CORE_BUY: dict[str, str] = {"USD": "VOO", "CAD": "VFV.TO"}
CORE_ETFS: frozenset[str] = frozenset(
    {
        "VOO",
        "IVV",
        "SPY",
        "SPLG",
        "VTI",
        "XEQT.TO",
        "VFV.TO",
        "XUS.TO",
        "ZSP.TO",
        "XIU.TO",
        "VEQT.TO",
        "NIFTYBEES.NS",
    }
)
STALE_DAYS = 14

_EPS = 1e-9


class Tier(str, Enum):
    CORE = "core"
    DYNAMIC = "dynamic"
    MOONSHOT = "moonshot"


TIER_TARGETS: dict[Tier, float] = {
    Tier.CORE: 0.30,
    Tier.DYNAMIC: 0.50,
    Tier.MOONSHOT: 0.20,
}


@dataclass(frozen=True)
class BookLine:
    ticker: str
    account_type: str
    currency: str
    quantity: float
    market_value_cad: float
    sector: str
    is_fund: bool
    tier: Tier
    relative_strength: float | None
    risk_verdict: str
    behavior_flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class AdviceItem:
    key: str
    as_of: str
    kind: str  # trim | stop_adding | route | glide | review
    ticker: str | None
    sector: str | None
    account_type: str | None
    currency: str | None
    shares: float | None
    amount_cad: float | None
    reason: str
    explainer: str
    warnings: tuple[str, ...]
    rules_version: str

    def to_row(self) -> dict[str, object]:
        return {
            "key": self.key,
            "as_of": self.as_of,
            "kind": self.kind,
            "ticker": self.ticker,
            "sector": self.sector,
            "account_type": self.account_type,
            "currency": self.currency,
            "shares": self.shares,
            "amount_cad": self.amount_cad,
            "reason": self.reason,
            "explainer": self.explainer,
            "warnings": list(self.warnings),
            "rules_version": self.rules_version,
        }


def make_key(
    as_of: str, kind: str, subject: str | None, account_type: str | None
) -> str:
    return f"{as_of}|{kind}|{subject}|{account_type}"


def book_total_cad(lines: list[BookLine], cash_cad: float) -> float:
    return sum(ln.market_value_cad for ln in lines) + cash_cad


def ticker_weights(lines: list[BookLine], cash_cad: float) -> dict[str, float]:
    total = book_total_cad(lines, cash_cad)
    if total <= 0:
        return {}
    out: dict[str, float] = {}
    for ln in lines:
        out[ln.ticker] = out.get(ln.ticker, 0.0) + ln.market_value_cad / total
    return out


def sector_weights(lines: list[BookLine], cash_cad: float) -> dict[str, float]:
    total = book_total_cad(lines, cash_cad)
    if total <= 0:
        return {}
    out: dict[str, float] = {}
    for ln in lines:
        if ln.is_fund:
            continue
        out[ln.sector] = out.get(ln.sector, 0.0) + ln.market_value_cad / total
    return out


_ACCOUNT_RANK = {name.lower(): i for i, name in enumerate(ACCOUNT_ORDER)}


def account_rank(account_type: str) -> int:
    """Trim order of an account label, case-insensitive (lower sells first).

    Labels outside ACCOUNT_ORDER are treated as other taxable accounts and sort last.
    """
    return _ACCOUNT_RANK.get(account_type.strip().lower(), len(ACCOUNT_ORDER))


def is_registered(account_type: str) -> bool:
    return account_type.strip().lower() in REGISTERED_ACCOUNTS


def _floor4(x: float) -> float:
    return math.floor(x * 10_000 + _EPS) / 10_000


def _split_trim(
    ticker: str,
    amount_cad: float,
    lines: list[BookLine],
    *,
    as_of: str,
    sector: str | None,
    reason: str,
    explainer: str,
    fractional: bool,
) -> list[AdviceItem]:
    """Take amount_cad of ticker from accounts in ACCOUNT_ORDER, never above holdings."""
    held: dict[str, tuple[float, float, str]] = {}  # account -> qty, mv, currency
    for ln in lines:
        if ln.ticker != ticker or ln.quantity <= 0 or ln.market_value_cad <= 0:
            continue
        q, mv, cur = held.get(ln.account_type, (0.0, 0.0, ln.currency))
        held[ln.account_type] = (q + ln.quantity, mv + ln.market_value_cad, cur)
    order = sorted(held, key=lambda a: (account_rank(a), -held[a][1], a))
    items: list[AdviceItem] = []
    remaining = amount_cad
    for acct in order:
        if remaining <= _EPS:
            break
        qty, mv, cur = held[acct]
        take = min(remaining, mv)
        remaining -= take
        pps = mv / qty
        raw = min(take / pps, qty)
        # Whole-shares flooring shortfall is deliberately not carried to the next account (conservative under-trim).
        if fractional:
            shares = min(_floor4(raw), qty)
            amount = take
        else:
            shares = float(math.floor(raw + _EPS))
            shares = min(shares, float(math.floor(qty)))
            amount = shares * pps
        if shares <= 0:
            continue
        # Any account that is not RRSP/TFSA/FHSA is taxable: a loss sale there
        # can trip the 30-day superficial loss rule.
        warnings = () if is_registered(acct) else ("superficial_loss_check",)
        items.append(
            AdviceItem(
                key=make_key(as_of, "trim", ticker, acct),
                as_of=as_of,
                kind="trim",
                ticker=ticker,
                sector=sector,
                account_type=acct,
                currency=cur,
                shares=shares,
                amount_cad=amount,
                reason=reason,
                explainer=explainer,
                warnings=warnings,
                rules_version=RULES_VERSION,
            )
        )
    return items


def concentration_advice(
    lines: list[BookLine],
    cash_cad: float,
    as_of: str,
    blocked: frozenset[str],
    fractional: bool = True,
    pending: dict[str, float] | None = None,
    blocked_sectors: frozenset[str] = frozenset(),
) -> list[AdviceItem]:
    """Stock and sector limits. `pending` is the CAD amount of open trims issued
    earlier (ticker -> CAD); it comes off the sector weight like a same-run trim.
    Sectors in `blocked_sectors` were trimmed this month (or hold an open sector
    trim): they still get "stop adding" but no new trim until next month."""
    total = book_total_cad(lines, cash_cad)
    if total <= 0:
        return []
    items: list[AdviceItem] = []

    # Stock rule (funds are diversified and never raise stock items).
    stock_mv: dict[str, float] = {}
    stock_sector: dict[str, str] = {}
    for ln in lines:
        if ln.is_fund:
            continue
        stock_mv[ln.ticker] = stock_mv.get(ln.ticker, 0.0) + ln.market_value_cad
        stock_sector[ln.ticker] = ln.sector
    trimmed: dict[str, float] = {}  # ticker -> CAD trimmed by stock rule
    earlier = pending or {}
    for ticker in sorted(stock_mv):
        w = stock_mv[ticker] / total
        if w >= STOCK_SOFT - _EPS:
            items.append(
                AdviceItem(
                    key=make_key(as_of, "stop_adding", ticker, None),
                    as_of=as_of,
                    kind="stop_adding",
                    ticker=ticker,
                    sector=None,
                    account_type=None,
                    currency=None,
                    shares=None,
                    amount_cad=None,
                    reason=f"{ticker} is {w:.1%} of the book (soft limit {STOCK_SOFT:.0%}); stop adding.",
                    explainer="concentration",
                    warnings=(),
                    rules_version=RULES_VERSION,
                )
            )
        if w > STOCK_HARD + _EPS and ticker not in blocked:
            amount = (w - STOCK_HARD) * total * TRIM_FRACTION
            trims = _split_trim(
                ticker,
                amount,
                lines,
                as_of=as_of,
                sector=None,
                reason=(
                    f"{ticker} is {w:.1%} of the book (hard limit {STOCK_HARD:.0%}); "
                    "trim one third of the excess."
                ),
                explainer="concentration",
                fractional=fractional,
            )
            items.extend(trims)
            trimmed[ticker] = sum(t.amount_cad or 0.0 for t in trims)

    # Sector rule (stocks with a known sector; funds and Unknown excluded).
    sector_mv: dict[str, float] = {}
    for ticker, mv in stock_mv.items():
        sec = stock_sector[ticker]
        if sec == "Unknown":
            continue
        sector_mv[sec] = sector_mv.get(sec, 0.0) + mv
    for sec in sorted(sector_mv):
        w = sector_mv[sec] / total
        if w >= SECTOR_SOFT - _EPS:
            items.append(
                AdviceItem(
                    key=make_key(as_of, "stop_adding", sec, None),
                    as_of=as_of,
                    kind="stop_adding",
                    ticker=None,
                    sector=sec,
                    account_type=None,
                    currency=None,
                    shares=None,
                    amount_cad=None,
                    reason=f"{sec} is {w:.1%} of the book (soft limit {SECTOR_SOFT:.0%}); stop adding.",
                    explainer="sector_concentration",
                    warnings=(),
                    rules_version=RULES_VERSION,
                )
            )
        if sec in blocked_sectors:
            continue
        after = (
            sector_mv[sec]
            - sum(
                trimmed.get(t, 0.0) + min(earlier.get(t, 0.0), stock_mv[t])
                for t in stock_mv
                if stock_sector[t] == sec
            )
        ) / total
        if after <= SECTOR_HARD + _EPS:
            continue
        need = (after - SECTOR_HARD) * total * TRIM_FRACTION
        names = sorted(
            (
                t
                for t in stock_mv
                if stock_sector[t] == sec and t not in trimmed and t not in blocked
            ),
            key=lambda t: (-stock_mv[t], t),
        )
        for ticker in names:
            if need <= _EPS:
                break
            take = min(need, stock_mv[ticker])
            trims = _split_trim(
                ticker,
                take,
                lines,
                as_of=as_of,
                sector=sec,
                reason=(
                    f"{sec} is {after:.1%} of the book (hard limit {SECTOR_HARD:.0%}); "
                    f"trim one third of the excess, largest names first ({ticker})."
                ),
                explainer="sector_concentration",
                fractional=fractional,
            )
            items.extend(trims)
            need -= take

    kind_rank = {"trim": 0, "stop_adding": 1}
    items.sort(
        key=lambda i: (
            kind_rank.get(i.kind, 9),
            i.ticker or i.sector or "",
            account_rank(i.account_type or ""),
        )
    )
    return items


# --- Tiers, routing, glide queue, review alerts ------------------------------

_SMALL_CAP_USD = 2e9
_TIER_ORDER: tuple[Tier, ...] = (Tier.CORE, Tier.DYNAMIC, Tier.MOONSHOT)


def classify_tier(
    ticker: str,
    is_fund: bool,
    market_cap_usd: float | None,
    overrides: dict[str, Tier],
) -> Tier:
    if ticker in overrides:
        return overrides[ticker]
    if ticker in CORE_ETFS:
        return Tier.CORE
    if is_fund:
        return Tier.DYNAMIC
    if market_cap_usd is not None and market_cap_usd < _SMALL_CAP_USD:
        return Tier.MOONSHOT
    return Tier.DYNAMIC


def tier_weights(lines: list[BookLine], cash_cad: float) -> dict[Tier, float]:
    out = {t: 0.0 for t in _TIER_ORDER}
    total = book_total_cad(lines, cash_cad)
    if total <= 0:
        return out
    for ln in lines:
        out[ln.tier] += ln.market_value_cad / total
    return out


def route_proceeds(
    amount_cad: float,
    currency: str,
    account_type: str,
    weights: dict[Tier, float],
    targets: dict[Tier, float],
    as_of: str,
    source_key: str,
) -> AdviceItem | None:
    """Send proceeds to the tier furthest below target (ties: core, dynamic, moonshot).

    Returns None when the destination is Core and the currency has no core ETF
    (routing never converts currency); the caller reports it.
    """
    tier = max(_TIER_ORDER, key=lambda t: targets[t] - weights.get(t, 0.0))
    gap = targets[tier] - weights.get(tier, 0.0)
    warnings: tuple[str, ...] = ()
    ticker: str | None = None
    if tier is Tier.CORE:
        if currency not in CORE_BUY:
            return None
        ticker = CORE_BUY[currency]
        if currency == "USD" and account_type.strip().lower() in ("tfsa", "fhsa"):
            warnings = ("us_dividend_withholding_15pct",)
    return AdviceItem(
        key=f"{as_of}|route|{source_key}",
        as_of=as_of,
        kind="route",
        ticker=ticker,
        sector=None,
        account_type=account_type,
        currency=currency,
        shares=None,
        amount_cad=amount_cad,
        reason=f"Route proceeds to the {tier.value} tier ({gap:.1%} below its target).",
        explainer="tier_route",
        warnings=warnings,
        rules_version=RULES_VERSION,
    )


def _stop_item(
    as_of: str, subject: str, ticker: str | None, reason: str, explainer: str
) -> AdviceItem:
    return AdviceItem(
        key=make_key(as_of, "stop_adding", subject, None),
        as_of=as_of,
        kind="stop_adding",
        ticker=ticker,
        sector=None,
        account_type=None,
        currency=None,
        shares=None,
        amount_cad=None,
        reason=reason,
        explainer=explainer,
        warnings=(),
        rules_version=RULES_VERSION,
    )


def moonshot_limits(
    lines: list[BookLine], cash_cad: float, as_of: str
) -> list[AdviceItem]:
    total = book_total_cad(lines, cash_cad)
    if total <= 0:
        return []
    per_name: dict[str, float] = {}
    for ln in lines:
        if ln.tier is Tier.MOONSHOT:
            per_name[ln.ticker] = per_name.get(ln.ticker, 0.0) + ln.market_value_cad
    items: list[AdviceItem] = []
    for ticker in sorted(per_name):
        w = per_name[ticker] / total
        if w > MOONSHOT_NAME_MAX + _EPS:
            items.append(
                _stop_item(
                    as_of,
                    f"moonshot:{ticker}",  # distinct from the stock-rule key for the same ticker
                    ticker,
                    f"{ticker} is {w:.1%} of the book (moonshot name max {MOONSHOT_NAME_MAX:.0%}); stop adding.",
                    "moonshot_limit",
                )
            )
    tier_w = sum(per_name.values()) / total
    if tier_w >= MOONSHOT_MAX - _EPS:
        items.append(
            _stop_item(
                as_of,
                "moonshot_tier",
                None,
                f"moonshot tier at max ({tier_w:.1%} of the book, max {MOONSHOT_MAX:.0%}); stop adding.",
                "moonshot_limit",
            )
        )
    return items


def _flagged(
    lines: list[BookLine], verdicts: set[str], blocked: frozenset[str]
) -> dict[str, list[BookLine]]:
    out: dict[str, list[BookLine]] = {}
    for ln in lines:
        if ln.risk_verdict in verdicts and ln.ticker not in blocked:
            out.setdefault(ln.ticker, []).append(ln)
    return out


def glide_queue(
    lines: list[BookLine],
    cash_cad: float,
    as_of: str,
    blocked: frozenset[str],
    already_queued_this_month: bool,
    core_target: float = TIER_TARGETS[Tier.CORE],
) -> list[AdviceItem]:
    """Up to two flagged non-core names per month while Core is below core_target."""
    if already_queued_this_month:
        return []
    if tier_weights(lines, cash_cad)[Tier.CORE] >= core_target - _EPS:
        return []
    cands = _flagged(
        [ln for ln in lines if ln.tier is not Tier.CORE],
        {"TRIM", "REDUCE", "REVIEW"},
        blocked,
    )

    def rs(ticker: str) -> float | None:
        vals = [
            ln.relative_strength
            for ln in cands[ticker]
            if ln.relative_strength is not None
        ]
        return min(vals) if vals else None

    def rank(ticker: str) -> tuple[int, float, str]:
        v = rs(ticker)
        return (1, 0.0, ticker) if v is None else (0, v, ticker)

    items: list[AdviceItem] = []
    for ticker in sorted(cands, key=rank)[:2]:
        first = cands[ticker][0]
        verdict = "/".join(sorted({ln.risk_verdict for ln in cands[ticker]}))
        items.append(
            AdviceItem(
                key=make_key(as_of, "glide", ticker, None),
                as_of=as_of,
                kind="glide",
                ticker=ticker,
                sector=first.sector,
                account_type=None,
                currency=None,
                shares=None,
                amount_cad=sum(ln.market_value_cad for ln in cands[ticker]),
                reason=(
                    f"{ticker} ({verdict}) is a candidate to fund the Core "
                    "while Core is below target."
                ),
                explainer="glide",
                warnings=(),
                rules_version=RULES_VERSION,
            )
        )
    return items


_VERDICT_LABELS: dict[str, str] = {
    "REDUCE": "broken trend (REDUCE)",
    "TRIM": "sell-side risk flag (TRIM)",
}


def review_alerts(
    lines: list[BookLine], as_of: str, blocked: frozenset[str]
) -> list[AdviceItem]:
    items: list[AdviceItem] = []
    flagged = _flagged(lines, {"TRIM", "REDUCE"}, blocked)
    for ticker in sorted(flagged):
        group = flagged[ticker]
        flags = {f for ln in group for f in ln.behavior_flags}
        if "winner_past_stop" in flags:
            explainer = "winner_past_stop"
        elif "disposition_risk" in flags:
            explainer = "disposition_risk"
        elif any(ln.risk_verdict == "REDUCE" for ln in group):
            explainer = "trend_break"
        else:
            explainer = "risk_trim"
        items.append(
            AdviceItem(
                key=make_key(as_of, "review", ticker, None),
                as_of=as_of,
                kind="review",
                ticker=ticker,
                sector=group[0].sector,
                account_type=None,
                currency=None,
                shares=None,
                amount_cad=sum(ln.market_value_cad for ln in group),
                reason=(
                    f"{ticker} has a "
                    + " and a ".join(
                        _VERDICT_LABELS[v]
                        for v in sorted({ln.risk_verdict for ln in group})
                    )
                    + "; review the position."
                ),
                explainer=explainer,
                warnings=(),
                rules_version=RULES_VERSION,
            )
        )
    return items
