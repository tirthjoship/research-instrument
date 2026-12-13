"""Market cap (USD) lookup with a JSON cache. Offline-safe: unknown -> None, never cached."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path


def _yf_fetch(ticker: str) -> float | None:
    try:
        import yfinance as yf  # lazy import for CI safety

        cap = yf.Ticker(ticker).info.get("marketCap")
        return float(cap) if cap else None
    except Exception:
        return None


class MarketCapProvider:
    def __init__(
        self,
        cache_path: str = "data/personal/market_cap_map.json",
        fetcher: Callable[[str], float | None] = _yf_fetch,
    ) -> None:
        self._path = Path(cache_path)
        self._fetch = fetcher
        self._cache: dict[str, float] = {}
        if self._path.exists():
            try:
                loaded = json.loads(self._path.read_text())
                if isinstance(loaded, dict):
                    self._cache = {str(k): float(v) for k, v in loaded.items()}
            except Exception:
                self._cache = {}

    def market_cap_usd(self, ticker: str) -> float | None:
        if ticker in self._cache:
            return self._cache[ticker]
        got = self._fetch(ticker)
        if got is None:
            return None
        self._cache[ticker] = float(got)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self._cache, indent=2))
        return float(got)
