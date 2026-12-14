"""yfinance per-ticker money-flow facts (ports.FlowFactsPort).

Point-in-time rule: eps_trend, calendar, option chains, institutional ownership %
and undated short interest are snapshots of "now" with no history. When
``as_of < today()`` they are look-ahead, so those fields are None; only dated
facts are kept (insider rows in the window, short interest dated <= as_of,
holder rows with a Date Reported <= as_of).

Every lookup is wrapped on its own: a failure leaves that field None and logs
``flow_fact_unavailable:{field}`` at DEBUG. NaN/inf facts normalise to None.

Pacing: each ticker costs about six Yahoo calls, so the adapter sleeps
``pause_s`` between tickers (``sleep`` is injectable for tests). A same-day
in-memory cache keyed on (ticker, as_of) skips repeat fetches within one
adapter instance; empty results are not cached, so a throttled ticker is
retried on the next call.
"""

import logging
import math
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

import yfinance as yf

from domain.money_flow import FlowFacts, facts_empty

logger = logging.getLogger(__name__)

INSIDER_WINDOW_DAYS = 183


def _num(x: Any) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _to_date(x: Any) -> date | None:
    if x is None or x != x:  # None or NaN/NaT
        return None
    try:
        if isinstance(x, datetime):
            return x.date()
        if isinstance(x, date):
            return x
        if isinstance(x, int | float):
            return datetime.fromtimestamp(float(x)).date()
        if hasattr(x, "to_pydatetime"):
            return x.to_pydatetime().date()  # type: ignore[no-any-return]
    except (ValueError, OverflowError, OSError):
        return None
    return None


class YFinanceFlowFactsAdapter:
    def __init__(
        self,
        ticker_factory: Callable[[str], Any] = yf.Ticker,
        today: Callable[[], date] = date.today,
        pause_s: float = 0.4,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._factory = ticker_factory
        self._today = today
        self._pause_s = pause_s
        self._sleep = sleep
        self._fetched_once = False
        self._cache: dict[tuple[str, date], FlowFacts] = {}

    def flow_facts(self, ticker: str, as_of: date) -> FlowFacts:
        cached = self._cache.get((ticker, as_of))
        if cached is not None:
            return cached
        if self._fetched_once and self._pause_s > 0:
            self._sleep(self._pause_s)
        self._fetched_once = True
        result = self._fetch(ticker, as_of)
        if not facts_empty(result):
            self._cache[(ticker, as_of)] = result
        return result

    def _fetch(self, ticker: str, as_of: date) -> FlowFacts:
        try:
            t = self._factory(ticker)
        except Exception as exc:  # noqa: BLE001
            logger.debug("flow_fact_unavailable:ticker %s", exc)
            return FlowFacts(ticker=ticker, facts_as_of=as_of)
        facts: dict[str, Any] = {}
        live = as_of >= self._today()  # snapshot-only fields valid only for today
        for name, fn, snap_only in (
            ("info", self._info, False),
            ("institutional_holders", self._holders, False),
            ("insider_transactions", self._insiders, False),
            ("eps_trend", self._eps, True),
            ("calendar", self._calendar, True),
            ("option_chain", self._options, True),
        ):
            if snap_only and not live:
                continue
            try:
                facts.update(fn(t, ticker, as_of, live))
            except Exception as exc:  # noqa: BLE001 - per-lookup isolation
                logger.debug("flow_fact_unavailable:%s %s", name, exc)
        return FlowFacts(ticker=ticker, facts_as_of=as_of, **facts)

    @staticmethod
    def _info(t: Any, ticker: str, as_of: date, live: bool) -> dict[str, Any]:
        info = t.info
        out: dict[str, Any] = {}
        # heldPercentInstitutions is a fraction (0.62 = 62%); FlowFacts wants percent points.
        held = _num(info.get("heldPercentInstitutions"))
        if held is not None and live:  # undated snapshot
            out["inst_held_pct"] = held * 100.0
        short_date = _to_date(info.get("dateShortInterest"))
        if short_date is not None and short_date > as_of:
            return out  # short interest published after as_of: look-ahead
        if short_date is None and not live:
            return out  # undated short interest is a snapshot of now
        # shortPercentOfFloat is a fraction and FlowFacts.short_pct_float is a fraction: as given.
        spf = _num(info.get("shortPercentOfFloat"))
        if spf is not None:
            out["short_pct_float"] = spf
        cur = _num(info.get("sharesShort"))
        prior = _num(info.get("sharesShortPriorMonth"))
        if cur is not None and prior is not None and prior > 0:
            out["short_change_pct"] = cur / prior - 1.0  # fraction (0.15 = +15%)
        if short_date is not None:
            out["short_as_of"] = short_date
        return out

    @staticmethod
    def _holders(t: Any, ticker: str, as_of: date, live: bool) -> dict[str, Any]:
        df = t.institutional_holders
        if df is None or df.empty:
            return {}
        num = den = 0.0
        latest: date | None = None
        for _, row in df.iterrows():
            rd = _to_date(row.get("Date Reported"))
            if rd is not None and rd > as_of:
                continue
            if rd is None and not live:
                continue  # undated holder row: snapshot of now
            shares, chg = _num(row.get("Shares")), _num(row.get("pctChange"))
            if shares is not None and shares > 0 and chg is not None:
                num += shares * chg
                den += shares
            if rd is not None and (latest is None or rd > latest):
                latest = rd
        out: dict[str, Any] = {}
        if den > 0:
            # pctChange is a fraction (0.02 = +2% position change); weighted by Shares,
            # converted to percent points to match FlowFacts units.
            out["inst_top_holders_change_pct"] = num / den * 100.0
        if latest is not None:
            out["inst_report_date"] = latest
        return out

    @staticmethod
    def _insiders(t: Any, ticker: str, as_of: date, live: bool) -> dict[str, Any]:
        df = t.insider_transactions
        if df is None or df.empty:
            return {}
        floor = as_of - timedelta(days=INSIDER_WINDOW_DAYS)
        net, seen = 0.0, False
        for _, row in df.iterrows():
            d = _to_date(row.get("Start Date"))
            shares = _num(row.get("Shares"))
            if d is None or shares is None or not (floor < d <= as_of):
                continue
            text = str(row.get("Text", "")).lower()
            # Shares is unsigned in Yahoo: sign comes from the description.
            # Gifts, awards and exercises are neither buys nor sells; skipped.
            if "sale" in text or "sold" in text:
                net -= shares
            elif "purchase" in text or "buy" in text or "bought" in text:
                net += shares
            else:
                continue
            seen = True
        return {"insider_net_shares_6m": net} if seen else {}

    @staticmethod
    def _eps(t: Any, ticker: str, as_of: date, live: bool) -> dict[str, Any]:
        df = t.eps_trend
        cur = _num(df.loc["0y", "current"])
        ago = _num(df.loc["0y", "30daysAgo"])
        if cur is None or ago is None or ago == 0.0:
            return {}
        # percent points: +10.0 means estimate up 10% in 30 days.
        return {"eps_revision_30d_pct": (cur - ago) / abs(ago) * 100.0}

    @staticmethod
    def _calendar(t: Any, ticker: str, as_of: date, live: bool) -> dict[str, Any]:
        cal = t.calendar
        dates = [d for d in (_to_date(x) for x in cal.get("Earnings Date", [])) if d]
        upcoming = sorted(d for d in dates if d >= as_of)
        return {"next_earnings": upcoming[0]} if upcoming else {}

    @staticmethod
    def _options(t: Any, ticker: str, as_of: date, live: bool) -> dict[str, Any]:
        if "." in ticker:  # exchange-suffixed (e.g. .TO) names: no option chains
            return {}
        expiries = t.options
        if not expiries:
            return {}
        chain = t.option_chain(expiries[0])
        calls = _num(chain.calls["openInterest"].sum())
        puts = _num(chain.puts["openInterest"].sum())
        if calls is None or puts is None or calls <= 0:
            return {}
        return {"put_call_oi": puts / calls}
