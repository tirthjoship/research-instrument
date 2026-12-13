"""Ingest snapshots, score picks, roll paper months (ADR-068). All writes go
through the append-only store, so rerunning is always safe."""

from __future__ import annotations

from typing import Callable

from application.snapshot_history import HistoricalSnapshot
from application.track_record_store import TrackRecordStore
from domain.track_record import (
    BENCHMARKS,
    COST_BPS,
    HORIZONS,
    Series,
    SnapshotRecord,
    month_result,
    rebalance_points,
    score_pick,
    snapshot_record,
)

HistoryLoader = Callable[[str], list[HistoricalSnapshot]]
PriceLoader = Callable[[str], Series]


class TrackRecordUseCase:
    def __init__(
        self, store: TrackRecordStore, history: HistoryLoader, prices: PriceLoader
    ) -> None:
        self._store = store
        self._history = history
        self._prices = prices

    def _snaps(self, market: str) -> list[SnapshotRecord]:
        return [
            SnapshotRecord.from_row(r)
            for r in self._store.read("snapshots")
            if r["market"] == market
        ]

    def ingest(self, market: str) -> int:
        rows = [
            snapshot_record(h.payload, market, h.commit_sha, h.committed_at).to_row()
            for h in self._history(market)
        ]
        return self._store.append_new("snapshots", rows)

    def score_picks(self, market: str) -> int:
        bench = self._prices(BENCHMARKS[market])
        rows = []
        for snap in self._snaps(market):
            if not snap.on_time:
                continue
            for ticker in snap.tickers:
                series = self._prices(ticker)
                for h in HORIZONS:
                    outcome = score_pick(snap, ticker, h, series, bench)
                    if outcome is not None:
                        rows.append(outcome.to_row())
        return self._store.append_new("pick_outcomes", rows)

    def roll_monthly(self, market: str) -> int:
        points = rebalance_points(self._snaps(market))
        bench = self._prices(BENCHMARKS[market])
        prev: tuple[str, ...] = ()
        rows = []
        for snap, nxt in zip(points, points[1:]):
            held = () if snap.abstained else snap.tickers
            prices = {t: self._prices(t) for t in held}
            result = month_result(prev, snap, nxt, prices, bench, COST_BPS[market])
            if result is None:
                break  # stop at the first incomplete month so turnover chains stay correct
            rows.append(result.to_row())
            prev = held
        return self._store.append_new("monthly", rows)
