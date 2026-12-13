from datetime import datetime, timedelta

from application.snapshot_history import HistoricalSnapshot
from application.track_record_store import TrackRecordStore
from application.track_record_use_case import TrackRecordUseCase


def _series(closes: list[float]) -> list[tuple[datetime, float]]:
    d0 = datetime(2026, 8, 1)
    return [(d0 + timedelta(days=i), c) for i, c in enumerate(closes)]


def _hist(as_of: str) -> HistoricalSnapshot:
    payload = {
        "as_of": as_of,
        "regime": "NEUTRAL",
        "abstained": False,
        "candidates": [{"ticker": f"T{i}", "composite": float(i)} for i in range(12)],
    }
    return HistoricalSnapshot(
        "us",
        f"data/sample/screen_{as_of}.json",
        "a" * 40,
        f"{as_of}T22:00:00+00:00",
        payload,
    )


def _uc(tmp_path) -> tuple[TrackRecordUseCase, TrackRecordStore]:  # type: ignore[no-untyped-def]
    store = TrackRecordStore(str(tmp_path / "tr"))
    long = _series([10.0 + i * 0.1 for i in range(120)])
    uc = TrackRecordUseCase(
        store,
        history=lambda m: [
            _hist("2026-08-03"),
            _hist("2026-09-01"),
            _hist("2026-10-01"),
        ],
        prices=lambda t: long,
    )
    return uc, store


def test_ingest_is_idempotent(tmp_path) -> None:  # type: ignore[no-untyped-def]
    uc, store = _uc(tmp_path)
    assert uc.ingest("us") == 3
    assert uc.ingest("us") == 0
    assert len(store.read("snapshots")) == 3


def test_score_picks_writes_both_horizons(tmp_path) -> None:  # type: ignore[no-untyped-def]
    uc, store = _uc(tmp_path)
    uc.ingest("us")
    n = uc.score_picks("us")
    assert n == 3 * 10 + 2 * 10  # 21d for all three; 63d not yet due for 2026-10-01
    assert uc.score_picks("us") == 0


def test_roll_monthly_writes_complete_months_only(tmp_path) -> None:  # type: ignore[no-untyped-def]
    uc, store = _uc(tmp_path)
    uc.ingest("us")
    assert uc.roll_monthly("us") == 2
    months = store.read("monthly")
    assert [m["month"] for m in months] == ["2026-08", "2026-09"]
    assert months[0]["turnover"] == 1.0
    assert months[1]["turnover"] == 0.0
    assert all(m["phase"] == "backfill" for m in months)
