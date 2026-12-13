"""Weekly advisor: build the book, apply the rules, write the private ledger."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any, Protocol

import yaml

from application.advisor_inputs import CashBalance
from application.advisor_ledger import AdvisorLedger, route_subject
from application.holdings_reader import Holding
from application.holdings_risk import HoldingsRiskAssessmentUseCase
from domain.advisor import (
    RULES_VERSION,
    STALE_DAYS,
    TIER_TARGETS,
    AdviceItem,
    BookLine,
    Tier,
    account_rank,
    book_total_cad,
    classify_tier,
    concentration_advice,
    glide_queue,
    moonshot_limits,
    review_alerts,
    route_proceeds,
    sector_weights,
    ticker_weights,
    tier_weights,
)
from domain.advisor_review import quarter_key

_FUND_TYPE = "EXCHANGE_TRADED_FUND"
_LOOKBACK_DAYS = 400
_ACTIONABLE_KINDS = frozenset({"trim", "route", "glide"})


class _SectorLookup(Protocol):
    def sector(self, ticker: str) -> str: ...


class _CapLookup(Protocol):
    def market_cap_usd(self, ticker: str) -> float | None: ...


@dataclass(frozen=True)
class OpenItem:
    """An actionable item from an earlier run still waiting for a decision."""

    key: str
    kind: str
    ticker: str | None
    account_type: str | None
    issued: str


@dataclass(frozen=True)
class AdviceReport:
    as_of: str
    holdings_date: str
    stale: bool
    items: tuple[AdviceItem, ...]
    ticker_weights: dict[str, float]
    sector_weights: dict[str, float]
    tier_weights: dict[Tier, float]
    warnings: tuple[str, ...]
    targets: dict[Tier, float] = field(default_factory=lambda: dict(TIER_TARGETS))
    open_items: tuple[OpenItem, ...] = ()


def _sale_line(lines: list[BookLine], ticker: str) -> BookLine | None:
    """The line a glide sale is taken from: first in trim account order, largest first."""
    held = [
        ln
        for ln in lines
        if ln.ticker == ticker and ln.quantity > 0 and ln.market_value_cad > 0
    ]
    if not held:
        return None
    return min(
        held, key=lambda ln: (account_rank(ln.account_type), -ln.market_value_cad)
    )


def load_explainers(
    path: str = "config/advisor_explainers.yaml",
) -> dict[str, dict[str, object]]:
    with open(path) as fh:
        data = yaml.safe_load(fh) or {}
    return {str(k): dict(v) for k, v in data.items()}


class AdviseUseCase:
    def __init__(
        self,
        risk: HoldingsRiskAssessmentUseCase,
        sectors: _SectorLookup,
        caps: _CapLookup,
        ledger: AdvisorLedger,
        usdcad: Callable[[], float | None],
    ) -> None:
        self._risk = risk
        self._sectors = sectors
        self._caps = caps
        self._ledger = ledger
        self._usdcad = usdcad

    def run(
        self,
        holdings: list[Holding],
        cash: list[CashBalance],
        overrides: dict[str, Tier],
        as_of: date,
        holdings_on: date,
        fractional: bool = True,
    ) -> AdviceReport:
        as_of_s = as_of.isoformat()
        warnings: list[str] = []
        lines, qty = self._build_lines(holdings, overrides, as_of, warnings)
        cash_cad_by = self._cash_in_cad(cash, warnings)
        cash_cad = sum(cad for _, cad in cash_cad_by)
        stale = (as_of - holdings_on).days > STALE_DAYS

        if not stale:
            self._close_changed(qty, as_of_s)
        month = as_of_s[:7]
        open_before = tuple(
            OpenItem(
                key=str(r["key"]),
                kind=str(r.get("kind")),
                ticker=None if r.get("ticker") is None else str(r["ticker"]),
                account_type=(
                    None if r.get("account_type") is None else str(r["account_type"])
                ),
                issued=str(r.get("as_of", "")),
            )
            for r in self._ledger.open_items(month)
        )
        blocked = self._ledger.blocked_tickers(month)
        review_blocked = self._ledger.review_blocked(month)
        targets = self._ledger.effective_targets(as_of)
        items = [
            *concentration_advice(
                lines,
                cash_cad,
                as_of_s,
                blocked,
                fractional,
                self._ledger.pending_trims(),
                self._ledger.blocked_sectors(month),
            ),
            *moonshot_limits(lines, cash_cad, as_of_s),
            *review_alerts(lines, as_of_s, review_blocked),
            *glide_queue(
                lines,
                cash_cad,
                as_of_s,
                review_blocked,
                self._ledger.glide_queued(month),
                core_target=targets[Tier.CORE],
            ),
        ]
        weights = tier_weights(lines, cash_cad)
        sources = self._route_sources(items, lines, cash_cad_by, warnings, as_of)
        for amount, currency, account, subject in sources:
            route = route_proceeds(
                amount, currency, account, weights, targets, as_of_s, subject
            )
            if route is None:
                if f"no_core_etf:{currency}" not in warnings:
                    warnings.append(f"no_core_etf:{currency}")
                continue
            items.append(route)
        if stale:
            warnings.append("stale_holdings")
            items = [i for i in items if i.kind not in _ACTIONABLE_KINDS]
        # A voided key can't be written again (the ledger dedupes by key), so the
        # owner could not decide it: say so rather than show it silently.
        voided = self._ledger.voided_keys()
        warnings.extend(
            f"voided_key_reissued:{i.key}" for i in items if i.key in voided
        )

        report = AdviceReport(
            as_of=as_of_s,
            holdings_date=holdings_on.isoformat(),
            stale=stale,
            items=tuple(items),
            ticker_weights=ticker_weights(lines, cash_cad),
            sector_weights=sector_weights(lines, cash_cad),
            tier_weights=weights,
            warnings=tuple(warnings),
            targets=targets,
            open_items=open_before,
        )
        if not stale:
            self._write(report, lines, qty, cash_cad, as_of)
        return report

    def _build_lines(
        self,
        holdings: list[Holding],
        overrides: dict[str, Tier],
        as_of: date,
        warnings: list[str],
    ) -> tuple[list[BookLine], dict[tuple[str, str], float]]:
        end = datetime.combine(as_of, time.max)
        result = self._risk.execute(holdings, end - timedelta(days=_LOOKBACK_DAYS), end)
        positions = result["positions"]
        if len(positions) != len(holdings):
            raise ValueError("risk assessment returned a different number of positions")
        lines: list[BookLine] = []
        qty: dict[tuple[str, str], float] = {}
        for h, p in zip(holdings, positions):
            if p.ticker != h.ticker:
                raise ValueError(f"position/holding mismatch: {p.ticker} vs {h.ticker}")
            k = (h.ticker, h.account_type)
            qty[k] = qty.get(k, 0.0) + h.shares
            if p.market_value_cad is None:
                warnings.append(f"no_value:{h.ticker}:{h.account_type}")
                continue
            is_fund = h.security_type == _FUND_TYPE
            cap = None if is_fund else self._caps.market_cap_usd(h.ticker)
            lines.append(
                BookLine(
                    ticker=h.ticker,
                    account_type=h.account_type,
                    currency=h.currency,
                    quantity=h.shares,
                    market_value_cad=p.market_value_cad,
                    sector="Fund" if is_fund else self._sectors.sector(h.ticker),
                    is_fund=is_fund,
                    tier=classify_tier(h.ticker, is_fund, cap, overrides),
                    relative_strength=p.relative_strength,
                    risk_verdict=p.verdict.value,
                    behavior_flags=tuple(p.behavior_flags),
                )
            )
        return lines, qty

    def _cash_in_cad(
        self, cash: list[CashBalance], warnings: list[str]
    ) -> list[tuple[CashBalance, float]]:
        """Each cash balance with its CAD value; balances without an FX rate are dropped."""
        out: list[tuple[CashBalance, float]] = []
        for c in cash:
            if c.currency == "CAD":
                out.append((c, c.amount))
                continue
            rate = self._usdcad() if c.currency == "USD" else None
            if rate is None:
                warnings.append(f"no_fx_cash:{c.account_type}:{c.currency}")
                continue
            out.append((c, c.amount * rate))
        return out

    def _route_sources(
        self,
        items: list[AdviceItem],
        lines: list[BookLine],
        cash: list[tuple[CashBalance, float]],
        warnings: list[str],
        as_of: date,
    ) -> list[tuple[float, str, str, str]]:
        """(amount CAD, currency, account, subject) for every pot of money to route.

        Trim proceeds, owner-accepted glide sales that have never been routed,
        and idle cash net of money that already has a trim or glide route
        (open, or a glide route issued in this run) for the same account and currency.
        """
        out: list[tuple[float, str, str, str]] = []
        for trim in [i for i in items if i.kind == "trim"]:
            if (
                trim.amount_cad is None
                or trim.currency is None
                or trim.account_type is None
            ):
                raise ValueError(
                    f"trim item missing amount/currency/account: {trim.key}"
                )
            out.append((trim.amount_cad, trim.currency, trim.account_type, trim.key))
        routed = self._ledger.routed_subjects()
        for advice, decision in self._ledger.sold_glide_decisions(as_of):
            key = str(advice["key"])
            subject = f"glide:{key}"
            if subject in routed:
                continue
            shares = decision.get("shares")
            if shares is None:
                warnings.append(f"glide_route_no_shares:{key}")
                continue
            line = _sale_line(lines, str(advice.get("ticker")))
            if line is None:
                warnings.append(f"glide_route_unpriced:{key}")
                continue
            per_share = line.market_value_cad / line.quantity
            out.append(
                (float(shares) * per_share, line.currency, line.account_type, subject)
            )
        covered: dict[tuple[str, str], float] = {}
        for amount, currency, account, subject in out:
            if not subject.startswith("glide:"):
                continue  # a trim proposed today has not been sold yet
            covered[(account, currency)] = (
                covered.get((account, currency), 0.0) + amount
            )
        for r in self._ledger.open_items():
            src = route_subject(str(r["key"])) if r.get("kind") == "route" else None
            if src is None or src.startswith("cash:"):
                continue
            k = (str(r.get("account_type")), str(r.get("currency")))
            covered[k] = covered.get(k, 0.0) + float(r.get("amount_cad") or 0.0)
        pending = self._ledger.routed_subjects(open_only=True)
        for bal, cad in cash:
            subject = f"cash:{bal.account_type}:{bal.currency}"
            if bal.amount <= 0 or subject in pending:
                continue
            remainder = cad - covered.get((bal.account_type, bal.currency), 0.0)
            if remainder > 0:
                out.append((remainder, bal.currency, bal.account_type, subject))
        return out

    def _close_changed(self, qty: dict[tuple[str, str], float], as_of_s: str) -> None:
        rows: list[dict[str, Any]] = []
        for r in self._ledger.open_items():
            if r.get("kind") != "trim" or "quantity_before" not in r:
                continue
            now = qty.get((str(r["ticker"]), str(r["account_type"])), 0.0)
            if now < float(r["quantity_before"]) - 1e-6:
                rows.append(
                    {
                        "key": f"{r['key']}|closure",
                        "advice_key": r["key"],
                        "as_of": as_of_s,
                        "reason": "holdings_changed",
                        "rules_version": RULES_VERSION,
                    }
                )
        if rows:
            self._ledger.append("closures", rows)

    def _write(
        self,
        report: AdviceReport,
        lines: list[BookLine],
        qty: dict[tuple[str, str], float],
        cash_cad: float,
        as_of: date,
    ) -> None:
        rows: list[dict[str, Any]] = []
        for item in report.items:
            row = item.to_row()
            if item.kind == "trim":
                row["quantity_before"] = qty.get(
                    (str(item.ticker), str(item.account_type)), 0.0
                )
            rows.append(row)
        self._ledger.append("advice", rows)
        tiers = {ln.ticker: ln.tier.value for ln in lines}
        self._ledger.append(
            "book_snapshots",
            [
                {
                    "key": report.as_of,
                    "as_of": report.as_of,
                    "total_cad": book_total_cad(lines, cash_cad),
                    "weights": report.ticker_weights,
                    "tiers": tiers,
                    "rules_version": RULES_VERSION,
                }
            ],
        )
        qk = quarter_key(as_of)
        self._ledger.append(
            "tier_membership",
            [
                {
                    "key": qk,
                    "as_of": report.as_of,
                    "tiers": tiers,
                    "rules_version": RULES_VERSION,
                }
            ],
        )
