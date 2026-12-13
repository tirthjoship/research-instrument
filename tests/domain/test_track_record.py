from datetime import datetime, timedelta

import pytest

from domain.track_record import (
    max_drawdown,
    month_result,
    phase_for,
    rebalance_points,
    score_pick,
    snapshot_record,
    summarize,
)


def _series(start: str, closes: list[float]) -> list[tuple[datetime, float]]:
    d0 = datetime.fromisoformat(start)
    return [(d0 + timedelta(days=i), c) for i, c in enumerate(closes)]


def _payload(as_of: str = "2026-08-03", abstained: bool = False) -> dict[str, object]:
    return {
        "as_of": as_of,
        "regime": "NEUTRAL",
        "abstained": abstained,
        "candidates": [{"ticker": f"T{i}", "composite": float(i)} for i in range(12)],
    }


def _snap(as_of: str = "2026-08-03", abstained: bool = False, committed: str | None = None):  # type: ignore[no-untyped-def]
    return snapshot_record(
        _payload(as_of, abstained),
        "us",
        "abc123",
        committed or f"{as_of}T22:49:17+00:00",
    )


TOP10 = tuple(f"T{i}" for i in range(11, 1, -1))


def test_snapshot_record_takes_top_ten_by_composite() -> None:
    r = _snap()
    assert r.tickers == TOP10
    assert r.on_time is True
    assert r.phase == "backfill"
    assert r.to_row()["key"] == "us|2026-08-03"


def test_abstained_snapshot_has_no_tickers() -> None:
    assert _snap(abstained=True).tickers == ()


def test_late_commit_is_not_on_time() -> None:
    assert _snap(committed="2026-08-10T10:00:00+00:00").on_time is False


def test_phase_boundary_is_lock_date() -> None:
    assert phase_for("2026-12-14") == "backfill"
    assert phase_for("2026-12-15") == "forward"


def test_score_pick_enters_after_as_of_and_exits_h_sessions_later() -> None:
    s = _series("2026-08-01", [10, 10, 10, 11, 12, 13, 14])
    b = _series("2026-08-01", [100] * 7)
    o = score_pick(_snap(), "T11", 2, s, b)
    assert o is not None
    assert o.entry_date == "2026-08-04"
    assert o.exit_date == "2026-08-06"
    assert o.ret == pytest.approx(13 / 11 - 1, abs=1e-6)
    assert o.bench_ret == 0.0
    assert o.excess == pytest.approx(o.ret, abs=1e-6)
    assert o.to_row()["key"] == "us|2026-08-03|T11|2"


def test_score_pick_not_yet_due_is_none() -> None:
    s = _series("2026-08-01", [10] * 7)
    assert score_pick(_snap(), "T11", 10, s, s) is None


def test_rebalance_points_first_on_time_snapshot_per_month() -> None:
    snaps = [
        _snap("2026-08-05"),
        _snap("2026-08-03", committed="2026-08-20T00:00:00+00:00"),
        _snap("2026-08-04"),
        _snap("2026-09-01"),
    ]
    assert [s.as_of for s in rebalance_points(snaps)] == ["2026-08-04", "2026-09-01"]


def _bench() -> list[tuple[datetime, float]]:
    return _series("2026-08-01", [100, 100, 100, 100, 100, 110, 110])


def test_month_result_first_month_pays_one_side_cost() -> None:
    snap, nxt = _snap("2026-08-03"), _snap("2026-08-05")
    prices = {t: _series("2026-08-01", [10, 10, 10, 10, 10, 12, 12]) for t in TOP10}
    m = month_result((), snap, nxt, prices, _bench(), cost_bps=10.0)
    assert m is not None
    assert m.start_date == "2026-08-04" and m.end_date == "2026-08-06"
    assert m.bench_ret == pytest.approx(0.10)
    assert m.gross == pytest.approx(0.20)
    assert m.turnover == pytest.approx(1.0)
    assert m.cost == pytest.approx(0.001)
    assert m.excess == pytest.approx(0.20 - 0.001 - 0.10)
    assert m.to_row()["key"] == "us|2026-08"


def test_month_result_abstain_sells_into_benchmark() -> None:
    snap, nxt = _snap("2026-08-03", abstained=True), _snap("2026-08-05")
    m = month_result(TOP10, snap, nxt, {}, _bench(), cost_bps=10.0)
    assert m is not None
    assert m.abstained is True
    assert m.gross == pytest.approx(0.10)
    assert m.excess == pytest.approx(-0.001)


def test_month_result_drops_names_without_entry_price() -> None:
    snap, nxt = _snap("2026-08-03"), _snap("2026-08-05")
    prices = {t: _series("2026-08-01", [10] * 7) for t in TOP10[1:]}
    m = month_result(TOP10, snap, nxt, prices, _bench(), cost_bps=10.0)
    assert m is not None
    assert m.n_held == 9


def test_month_result_incomplete_month_is_none() -> None:
    snap, nxt = _snap("2026-08-03"), _snap("2026-08-07")
    assert month_result((), snap, nxt, {}, _bench(), cost_bps=10.0) is None


def test_max_drawdown() -> None:
    assert max_drawdown([0.1, -0.5, 0.2]) == pytest.approx(-0.5)
    assert max_drawdown([]) == 0.0


def test_summarize_separates_phases() -> None:
    months = [
        {
            "phase": "backfill",
            "month": "2026-08",
            "excess": 0.01,
            "net": 0.02,
            "bench_ret": 0.01,
        },
        {
            "phase": "backfill",
            "month": "2026-09",
            "excess": -0.01,
            "net": 0.0,
            "bench_ret": 0.01,
        },
        {
            "phase": "forward",
            "month": "2026-12",
            "excess": 0.05,
            "net": 0.06,
            "bench_ret": 0.01,
        },
    ]
    picks = [
        {"phase": "backfill", "horizon": 21, "excess": 0.02},
        {"phase": "backfill", "horizon": 21, "excess": -0.02},
        {"phase": "backfill", "horizon": 63, "excess": 0.02},
    ]
    s = summarize(months, picks, "backfill")
    assert s["n_months"] == 2
    assert s["mean_excess"] == pytest.approx(0.0)
    assert s["ci_low"] is not None
    assert s["hit_rate_21"] == pytest.approx(0.5)
    assert s["n_picks_63"] == 1
    f = summarize(months, picks, "forward")
    assert f["n_months"] == 1 and f["ci_low"] is None and f["hit_rate_21"] is None
