"""Owner-entered advisor inputs: cash balances, tier overrides, holdings date/file."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import yaml

from application.holdings_reader import CURRENCY_TYPE, _get
from domain.advisor import Tier

_AS_OF = re.compile(r"As of (\d{4}-\d{2}-\d{2})")
_NAME = re.compile(r"holdings-report-.*\.csv$")


@dataclass(frozen=True)
class CashBalance:
    account_type: str
    currency: str
    amount: float


def load_cash(path: str) -> list[CashBalance]:
    p = Path(path)
    if not p.exists():
        return []
    data = yaml.safe_load(p.read_text()) or {}
    out: list[CashBalance] = []
    for account, by_ccy in data.items():
        for ccy, amount in (by_ccy or {}).items():
            out.append(CashBalance(str(account), str(ccy).upper(), float(amount)))
    return out


def load_export_cash(path: str) -> list[CashBalance]:
    """Cash per (account, currency) from the export's CURRENCY rows."""
    p = Path(path)
    if not p.exists():
        return []
    out: list[CashBalance] = []
    with p.open(newline="") as fh:
        for row in csv.DictReader(fh):
            if _get(row, "security type").upper() != CURRENCY_TYPE:
                continue
            raw = _get(row, "market value") or _get(row, "quantity")
            try:
                amount = float(raw.replace(",", ""))
            except ValueError:
                continue
            if amount == 0:
                continue
            currency = (
                _get(row, "market value currency") or _get(row, "symbol")
            ).upper()
            account = _get(row, "account type") or _get(row, "account classification")
            out.append(CashBalance(account, currency, amount))
    return out


def merge_cash(
    base: list[CashBalance], override: list[CashBalance]
) -> list[CashBalance]:
    """Owner-entered balances replace exported ones for the same account and currency."""
    by_key = {(c.account_type, c.currency): c for c in override}
    merged = [by_key.pop((c.account_type, c.currency), c) for c in base]
    return merged + list(by_key.values())


def load_tier_overrides(path: str) -> dict[str, Tier]:
    p = Path(path)
    if not p.exists():
        return {}
    data = yaml.safe_load(p.read_text()) or {}
    out: dict[str, Tier] = {}
    for ticker, value in data.items():
        try:
            out[str(ticker)] = Tier(str(value))
        except ValueError:
            raise ValueError(f"unknown tier {value!r} for {ticker}") from None
    return out


def _footer_date(path: str) -> date | None:
    for line in reversed(Path(path).read_text().splitlines()):
        if line.strip():
            m = _AS_OF.search(line)
            if m:
                return date.fromisoformat(m.group(1))
            return None
    return None


def holdings_date(path: str, as_of_override: str | None) -> date:
    if as_of_override:
        return date.fromisoformat(as_of_override)
    footer = _footer_date(path)
    if footer is not None:
        return footer
    return datetime.fromtimestamp(Path(path).stat().st_mtime).date()


def newest_holdings_file(folder: str = "data/personal") -> str:
    candidates = [
        p for p in Path(folder).glob("holdings-report-*.csv") if _NAME.search(p.name)
    ]
    if candidates:
        return str(max(candidates, key=lambda p: (holdings_date(str(p), None), p.name)))
    return str(Path(folder) / "holdings.csv")
