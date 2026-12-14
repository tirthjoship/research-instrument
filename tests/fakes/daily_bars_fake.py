"""In-memory DailyBarsPort fake."""

from datetime import date

from domain.ports import DailyBar


class FakeDailyBars:
    def __init__(self, bars: dict[str, list[DailyBar]]) -> None:
        self._bars = bars
        self.calls: list[tuple[list[str], date, date]] = []

    def daily_bars(
        self, tickers: list[str], start: date, end: date
    ) -> dict[str, list[DailyBar]]:
        self.calls.append((list(tickers), start, end))
        out: dict[str, list[DailyBar]] = {}
        for t in tickers:
            rows = [b for b in self._bars.get(t, []) if start <= b.day <= end]
            if rows:
                out[t] = rows
        return out
