"""YFinanceDailyBarsAdapter: stubbed download, no network."""

from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from adapters.data.daily_bars_adapter import YFinanceDailyBarsAdapter

START, END = date(2026, 1, 5), date(2026, 1, 9)


def _frame(tickers: list[str], days: int = 7, bad: dict[str, Any] | None = None) -> Any:
    idx = pd.bdate_range("2026-01-05", periods=days)
    cols = pd.MultiIndex.from_product([tickers, ["Close", "Volume"]])
    data = np.tile([10.0, 1000.0], (days, len(tickers)))
    df = pd.DataFrame(data, index=idx, columns=cols)
    for (t, f, i), v in (bad or {}).items():
        df.loc[idx[i], (t, f)] = v
    return df


def _adapter(download: Any, **kw: Any) -> YFinanceDailyBarsAdapter:
    return YFinanceDailyBarsAdapter(download=download, sleep=lambda s: None, **kw)


def test_bars_chunk_and_drop_after_end() -> None:
    calls: list[list[str]] = []

    def dl(tickers: list[str], **kw: Any) -> Any:
        calls.append(list(tickers))
        assert kw["auto_adjust"] is True and kw["group_by"] == "ticker"
        return _frame(list(tickers))

    tickers = [f"T{i:02d}" for i in range(85)]
    out = _adapter(dl).daily_bars(tickers, START, END)
    assert [len(c) for c in calls] == [40, 40, 5]
    assert len(out) == 85
    assert max(b.day for b in out["T00"]) == END
    assert len(out["T00"]) == 5


def test_bars_retry_then_absent() -> None:
    sleeps: list[float] = []
    n = {"c": 0}

    def dl(tickers: list[str], **kw: Any) -> Any:
        n["c"] += 1
        if n["c"] <= 2:
            raise RuntimeError("throttled")
        return pd.DataFrame()

    a = YFinanceDailyBarsAdapter(download=dl, sleep=sleeps.append)
    assert a.daily_bars(["AAA"], START, END) == {}
    assert n["c"] == 3
    assert sleeps == [2.0, 4.0]


def test_bars_drops_nonfinite_and_nonpositive_and_missing_ticker() -> None:
    bad = {
        ("AAA", "Close", 0): float("nan"),
        ("AAA", "Volume", 1): float("inf"),
        ("AAA", "Close", 2): 0.0,
    }

    def dl(tickers: list[str], **kw: Any) -> Any:
        return _frame(["AAA"], bad=bad)

    out = _adapter(dl).daily_bars(["AAA", "BBB"], START, END)
    assert "BBB" not in out
    assert [b.day.day for b in out["AAA"]] == [8, 9]


def test_bars_single_flat_frame() -> None:
    def dl(tickers: list[str], **kw: Any) -> Any:
        return _frame(["AAA"])["AAA"]

    assert len(_adapter(dl).daily_bars(["AAA"], START, END)["AAA"]) == 5


def test_bars_cache_hit_skips_download(tmp_path: Path) -> None:
    n = {"c": 0}

    def dl(tickers: list[str], **kw: Any) -> Any:
        n["c"] += 1
        return _frame(list(tickers))

    a = _adapter(dl, cache_dir=tmp_path)
    first = a.daily_bars(["BBB", "AAA"], START, END)
    second = a.daily_bars(["AAA", "BBB"], START, END)
    assert n["c"] == 1
    assert first == second


def test_recent_end_bypasses_cache(tmp_path: Path) -> None:
    n = {"c": 0}

    def dl(tickers: list[str], **kw: Any) -> Any:
        n["c"] += 1
        return _frame(list(tickers))

    a = YFinanceDailyBarsAdapter(
        download=dl,
        sleep=lambda s: None,
        cache_dir=tmp_path,
        today=lambda: date(2026, 1, 10),
    )
    a.daily_bars(["AAA"], START, END)
    a.daily_bars(["AAA"], START, END)
    assert n["c"] == 2
    assert not any(tmp_path.rglob("*.json"))


def test_old_end_is_cached(tmp_path: Path) -> None:
    n = {"c": 0}

    def dl(tickers: list[str], **kw: Any) -> Any:
        n["c"] += 1
        return _frame(list(tickers))

    a = YFinanceDailyBarsAdapter(
        download=dl,
        sleep=lambda s: None,
        cache_dir=tmp_path,
        today=lambda: date(2026, 3, 1),
    )
    a.daily_bars(["AAA"], START, END)
    a.daily_bars(["AAA"], START, END)
    assert n["c"] == 1


def test_partial_chunk_not_cached(tmp_path: Path) -> None:
    n = {"c": 0}

    def dl(tickers: list[str], **kw: Any) -> Any:
        n["c"] += 1
        return _frame(["AAA"])  # BBB missing

    a = _adapter(dl, cache_dir=tmp_path)
    assert set(a.daily_bars(["AAA", "BBB"], START, END)) == {"AAA"}
    a.daily_bars(["AAA", "BBB"], START, END)
    assert n["c"] == 2
    assert not any(tmp_path.rglob("*.json"))


def test_corrupt_cache_is_a_miss(tmp_path: Path) -> None:
    def dl(tickers: list[str], **kw: Any) -> Any:
        return _frame(list(tickers))

    a = _adapter(dl, cache_dir=tmp_path)
    key = a._key(["AAA"], START, END)
    (tmp_path / key).mkdir()
    (tmp_path / key / "2026-01-01T00-00-00.json").write_text("{not json")
    assert len(a.daily_bars(["AAA"], START, END)["AAA"]) == 5
    (tmp_path / key / "2026-01-02T00-00-00.json").write_text('{"AAA": [["bad"]]}')
    assert len(a.daily_bars(["AAA"], START, END)["AAA"]) == 5


def test_failed_chunk_logs_warning(caplog: Any) -> None:
    import logging

    def dl(tickers: list[str], **kw: Any) -> Any:
        raise RuntimeError("x")

    with caplog.at_level(logging.WARNING):
        _adapter(dl).daily_bars(["AAA"], START, END)
    assert any(r.levelno == logging.WARNING for r in caplog.records)
