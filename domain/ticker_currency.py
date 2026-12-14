"""Trading currency of a yfinance ticker, inferred from its exchange suffix."""

from __future__ import annotations

_CAD_SUFFIXES = (".TO", ".V", ".NE", ".CN")
_INR_SUFFIXES = (".NS", ".BO")


def currency_of(ticker: str) -> str:
    """USD unless the ticker carries a Canadian (CAD) or Indian (INR) suffix."""
    upper = ticker.upper()
    if upper.endswith(_CAD_SUFFIXES):
        return "CAD"
    if upper.endswith(_INR_SUFFIXES):
        return "INR"
    return "USD"
