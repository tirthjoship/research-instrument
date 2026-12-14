"""Batched yfinance daily bars (ports.DailyBarsPort), chunked, retried, optionally cached."""

import hashlib
import logging
import math
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import yfinance as yf

from adapters.data.cache_mixin import CachingMixin
from domain.ports import DailyBar

logger = logging.getLogger(__name__)


class YFinanceDailyBarsAdapter:
    def __init__(
        self,
        download: Callable[..., Any] = yf.download,
        chunk: int = 40,
        pause_s: float = 1.0,
        retries: int = 2,
        cache_dir: Path | None = None,
        sleep: Callable[[float], None] = time.sleep,
        today: Callable[[], date] = date.today,
    ) -> None:
        self._download = download
        self._chunk = max(1, chunk)
        self._pause_s = pause_s
        self._retries = retries
        self._sleep = sleep
        self._today = today
        self._cache = CachingMixin(cache_dir) if cache_dir is not None else None

    def daily_bars(
        self, tickers: list[str], start: date, end: date
    ) -> dict[str, list[DailyBar]]:
        names = sorted(set(tickers))
        out: dict[str, list[DailyBar]] = {}
        for i in range(0, len(names), self._chunk):
            if i > 0:
                self._sleep(self._pause_s)
            out.update(self._fetch_chunk(names[i : i + self._chunk], start, end))
        return out

    @staticmethod
    def _key(chunk: list[str], start: date, end: date) -> str:
        raw = f"{','.join(chunk)}|{start.isoformat()}|{end.isoformat()}"
        return "daily_bars_" + hashlib.sha256(raw.encode()).hexdigest()[:24]

    def _fetch_chunk(
        self, chunk: list[str], start: date, end: date
    ) -> dict[str, list[DailyBar]]:
        key = self._key(chunk, start, end)
        # A recent `end` may include a partial intraday bar: never read or write the cache.
        use_cache = self._cache is not None and end < self._today() - timedelta(days=1)
        if self._cache is not None and use_cache:
            cached = self._load(self._cache, key)
            if cached is not None:
                return cached
        frame = self._download_with_retry(chunk, start, end)
        if frame is None:
            return {}
        result: dict[str, list[DailyBar]] = {}
        for t in chunk:
            bars = self._bars_for(frame, t, end)
            if bars:
                result[t] = bars
        # Never cache a chunk with a missing ticker (a transient miss would stick).
        if self._cache is not None and use_cache and len(result) == len(chunk):
            self._cache.save_to_cache(
                key,
                {
                    t: [[b.day.isoformat(), b.close, b.volume] for b in bs]
                    for t, bs in result.items()
                },
            )
        return result

    @staticmethod
    def _load(cache: CachingMixin, key: str) -> dict[str, list[DailyBar]] | None:
        try:
            hit = cache.load_from_cache(key)
            if hit is None:
                return None
            return {
                t: [
                    DailyBar(date.fromisoformat(d), float(c), float(v))
                    for d, c, v in rows
                ]
                for t, rows in hit.items()
            }
        except Exception as exc:  # noqa: BLE001 - corrupt cache is a miss
            logger.debug("daily_bars_cache_corrupt %s", exc)
            return None

    def _download_with_retry(
        self, chunk: list[str], start: date, end: date
    ) -> Any | None:
        for attempt in range(self._retries + 1):
            try:
                # yfinance `end` is exclusive, so request one extra day.
                frame = self._download(
                    chunk,
                    start=start.isoformat(),
                    end=(end + timedelta(days=1)).isoformat(),
                    auto_adjust=True,
                    group_by="ticker",
                    progress=False,
                )
                if frame is not None and not frame.empty:
                    return frame
                logger.debug("daily_bars_empty chunk_size=%d", len(chunk))
            except Exception as exc:  # noqa: BLE001 - Yahoo failures are many-shaped
                logger.debug("daily_bars_error %s", exc)
            if attempt < self._retries:
                self._sleep(2.0 * (2**attempt))  # 2s, then 4s
        logger.warning("daily_bars_failed chunk_size=%d after retries", len(chunk))
        return None

    @staticmethod
    def _bars_for(frame: Any, ticker: str, end: date) -> list[DailyBar]:
        try:
            cols = frame.columns
            if getattr(cols, "nlevels", 1) > 1:
                if ticker not in cols.get_level_values(0):
                    return []
                sub = frame[ticker]
            else:
                sub = frame  # single-ticker flat frame
            closes = sub["Close"]
            vols = sub["Volume"]
        except (KeyError, TypeError):
            return []
        bars: list[DailyBar] = []
        for ts, close, vol in zip(sub.index, closes, vols, strict=True):
            try:
                day = ts.date() if isinstance(ts, datetime) else ts
                c, v = float(close), float(vol)
            except (TypeError, ValueError, AttributeError):
                continue
            if not (math.isfinite(c) and math.isfinite(v)) or c <= 0.0:
                continue
            if day > end:
                continue
            bars.append(DailyBar(day=day, close=c, volume=v))
        bars.sort(key=lambda b: b.day)
        return bars
