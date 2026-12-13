"""Read a brokerage holdings CSV into domain-friendly Holding rows. Maps broker
symbols to yfinance tickers (TSX -> .TO, class shares dot -> dash). PRIVACY: this
only reads a local gitignored file; nothing is transmitted here."""

from __future__ import annotations

import csv
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

from domain.ticker_currency import currency_of

if TYPE_CHECKING:
    from domain.models import Holding as DomainHolding


@dataclass(frozen=True)
class Holding:
    ticker: str
    shares: float
    cost_basis: float
    account_type: str
    currency: str = "CAD"
    security_type: str = "EQUITY"


_TSX = {"TSX", "TSE", "XTSE"}
_TSXV = {"TSXV", "XTSX", "CVE"}
_NSE = {"NSE"}
_BSE = {"BSE"}


def _get(row: dict[str, str], name: str) -> str:
    for k, v in row.items():
        if k.strip().lower() == name:
            return (v or "").strip()
    return ""


_SUFFIX = {**dict.fromkeys(_TSX, ".TO"), **dict.fromkeys(_TSXV, ".V")}
_SUFFIX.update({"NSE": ".NS", "BSE": ".BO"})

CURRENCY_TYPE = "CURRENCY"


def _to_yf(symbol: str, exchange: str) -> str:
    ex = exchange.upper()
    suffix = _SUFFIX.get(ex, "")
    # Some exports already carry the suffix (BCE.TO); don't add it twice.
    if suffix and symbol.upper().endswith(suffix.upper()):
        symbol = symbol[: -len(suffix)]
    base = symbol.replace(".", "-")  # class shares: BRK.B -> BRK-B
    if ex in _TSX:
        return f"{base}.TO"
    if ex in _TSXV:
        return f"{base}.V"
    if ex in _NSE:
        return f"{base}.NS"
    if ex in _BSE:
        return f"{base}.BO"
    return base


def make_manual_holding(
    ticker: str,
    shares: float,
    cost_basis: float,
    account_type: str = "TFSA",
) -> Holding:
    """Build a Holding from user-supplied fields.

    Ticker is uppercased automatically.  ``account_type`` defaults to ``"TFSA"``.

    Args:
        ticker: Stock ticker symbol (will be uppercased).
        shares: Number of shares held.
        cost_basis: Total book value / cost basis in account currency.
        account_type: Account type label (e.g. "TFSA", "RRSP", "Non-reg").

    Returns:
        A frozen :class:`Holding` ready to append to ``st.session_state["book"]``.
    """
    return Holding(
        ticker=ticker.upper().strip(),
        shares=shares,
        cost_basis=cost_basis,
        account_type=account_type,
    )


def aggregate_to_book(holdings: list[Holding]) -> list["DomainHolding"]:
    """Aggregate broker rows by ticker into domain Holdings for the portfolio view.

    A real book holds the same ticker across several accounts (FHSA, TFSA, …).
    The portfolio tab wants one row per stock, so shares and book value are summed
    per ticker and the purchase price is the book-value-weighted average
    (total_cost / total_shares).

    Rows whose aggregate cannot yield a positive purchase_price (zero/blank book
    value, e.g. a cash-like position) are dropped — domain ``Holding`` forbids a
    non-positive price, and we never fabricate one. ``purchase_date`` is left
    blank because the broker export carries no per-lot date; nothing in the
    portfolio view reads it.
    """
    from collections import defaultdict

    from domain.models import Holding as DomainHolding

    shares: dict[str, float] = defaultdict(float)
    cost: dict[str, float] = defaultdict(float)
    for h in holdings:
        shares[h.ticker] += h.shares
        cost[h.ticker] += h.cost_basis

    book: list[DomainHolding] = []
    for ticker, qty in shares.items():
        if qty <= 0 or cost[ticker] <= 0:
            continue
        book.append(
            DomainHolding(
                symbol=ticker,
                quantity=qty,
                purchase_price=cost[ticker] / qty,
                purchase_date="",
                notes="aggregated from holdings.csv",
            )
        )
    return book


def aggregate_holdings_by_ticker(holdings: list[Holding]) -> list[Holding]:
    """Sum shares/cost basis per ticker across accounts, keeping the Holding shape.

    A real book holds the same ticker across several accounts (FHSA, TFSA, a
    non-registered account, ...). Every consumer downstream of read_holdings()
    other than the Portfolio tab's own aggregate_to_book() assumed one row per
    ticker and broke (StreamlitDuplicateElementKey) or double-counted when that
    wasn't true. This mirrors aggregate_to_book()'s summing logic but returns the
    same Holding type (ticker/shares/cost_basis/account_type) instead of
    converting to domain.models.Holding, so it's a drop-in replacement for
    read_holdings()'s output wherever one row per ticker is required.

    account_type: kept as-is when every lot for a ticker shares the same value;
    cleared to "" when lots span different account types, so
    application/narrator.py's capital-gains-tax-friction claim (only emitted for
    TFSA/RRSP/FHSA) is never asserted for a ticker where part of the position is
    actually in a different, non-matching account.
    """
    from collections import defaultdict

    shares: dict[str, float] = defaultdict(float)
    cost: dict[str, float] = defaultdict(float)
    account_types: dict[str, set[str]] = defaultdict(set)
    order: list[str] = []
    first: dict[str, Holding] = {}
    for h in holdings:
        if h.ticker not in shares:
            order.append(h.ticker)
            first[h.ticker] = h
        shares[h.ticker] += h.shares
        cost[h.ticker] += h.cost_basis
        account_types[h.ticker].add(h.account_type)

    out: list[Holding] = []
    for ticker in order:
        accounts = account_types[ticker]
        account_type = next(iter(accounts)) if len(accounts) == 1 else ""
        out.append(
            Holding(
                ticker=ticker,
                shares=shares[ticker],
                cost_basis=cost[ticker],
                account_type=account_type,
                currency=first[ticker].currency,
                security_type=first[ticker].security_type,
            )
        )
    return out


def read_holdings(path: str) -> list[Holding]:
    """Parse the CSV; skip blank-symbol / non-numeric-quantity / zero-share rows
    and cash (CURRENCY) rows."""
    if not os.path.exists(path):
        return []
    out: list[Holding] = []
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            sym = _get(row, "symbol")
            if not sym:
                continue
            try:
                shares = float(_get(row, "quantity").replace(",", ""))
            except ValueError:
                continue
            if shares == 0:
                continue
            if _get(row, "security type").upper() == CURRENCY_TYPE:
                continue  # cash line, not a position (see load_export_cash)
            try:
                cost = float(_get(row, "book value (cad)").replace(",", "") or 0)
            except ValueError:
                cost = 0.0
            ticker = _to_yf(sym, _get(row, "exchange"))
            out.append(
                Holding(
                    ticker=ticker,
                    shares=shares,
                    cost_basis=cost,
                    account_type=_get(row, "account type")
                    or _get(row, "account classification"),
                    # No currency column: infer from the ticker suffix, never
                    # assume CAD (a USD stock would route to a CAD fund).
                    currency=(
                        _get(row, "market price currency") or currency_of(ticker)
                    ).upper(),
                    security_type=(_get(row, "security type") or "EQUITY").upper(),
                )
            )
    return out
