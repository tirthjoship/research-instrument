from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from adapters.visualization.advisor_view import (
    advisor_rows,
    load_latest_advice,
    summary_line,
)


def _row(**kw: object) -> dict[str, object]:
    base: dict[str, object] = {
        "key": "k",
        "as_of": "2026-12-07",
        "kind": "trim",
        "ticker": "AAPL",
        "sector": "Tech",
        "account_type": "RRSP",
        "currency": "USD",
        "shares": 3.5,
        "amount_cad": 1234.5,
        "reason": "over hard limit",
        "explainer": "concentration",
        "warnings": [],
        "rules_version": "advisor-v1",
    }
    base.update(kw)
    return base


def _write(root: Path, rows: list[dict[str, object]]) -> None:
    (root / "advice.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")


def test_local_file_latest_as_of_only(tmp_path: Path) -> None:
    _write(
        tmp_path,
        [_row(key="a", as_of="2026-11-30"), _row(key="b"), _row(key="c", ticker="X")],
    )
    got = load_latest_advice(str(tmp_path))
    assert got is not None
    assert [r["key"] for r in got] == ["b", "c"]


def test_missing_everything_returns_none(tmp_path: Path) -> None:
    assert load_latest_advice(str(tmp_path / "nope"), token=None) is None
    assert load_latest_advice(None, token=None) is None


def test_http_fetch_injected() -> None:
    calls: list[tuple[str, dict[str, str]]] = []

    def fake(url: str, headers: dict[str, str]) -> str:
        calls.append((url, headers))
        return json.dumps(_row(key="h")) + "\n"

    got = load_latest_advice(None, repo="o/r", token="tok", fetch=fake)
    assert got is not None and got[0]["key"] == "h"
    url, headers = calls[0]
    assert url == "https://api.github.com/repos/o/r/contents/advice.jsonl"
    assert headers["Authorization"] == "Bearer tok"
    assert headers["Accept"] == "application/vnd.github.raw+json"


def test_http_fallback_when_local_missing(tmp_path: Path) -> None:
    got = load_latest_advice(
        str(tmp_path / "nope"), token="t", fetch=lambda u, h: json.dumps(_row()) + "\n"
    )
    assert got is not None and len(got) == 1


def test_fetch_error_returns_none() -> None:
    def boom(url: str, headers: dict[str, str]) -> str:
        raise OSError("down")

    assert load_latest_advice(None, token="t", fetch=boom) is None


def test_empty_file_returns_empty_list(tmp_path: Path) -> None:
    (tmp_path / "advice.jsonl").write_text("")
    assert load_latest_advice(str(tmp_path)) == []


def test_advisor_rows_order_and_fields() -> None:
    items = [
        _row(kind="review", ticker="R", shares=None, amount_cad=None),
        _row(kind="stop_adding", ticker="S"),
        _row(kind="route", ticker="VOO", explainer="routing"),
        _row(kind="trim"),
    ]
    ex = {"concentration": {"title": "Single-stock concentration"}}
    rows = advisor_rows(items, ex)
    assert [r["Action"] for r in rows] == ["Trim", "Route", "Stop adding", "Review"]
    first = rows[0]
    assert set(first) == {
        "Action",
        "Ticker",
        "Account",
        "Shares",
        "CAD",
        "Why",
        "Learn",
    }
    assert first["Shares"] == "3.5"
    assert first["CAD"] == "1,234"
    assert first["Learn"] == "Single-stock concentration"
    assert rows[1]["Learn"] == "routing"
    assert rows[3]["Shares"] == "" and rows[3]["CAD"] == ""


def test_summary_line_counts() -> None:
    line = summary_line([_row(), _row(), _row(kind="route")])
    assert "2 trim" in line and "1 route" in line


def test_malformed_line_returns_none_and_warns(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "advice.jsonl").write_text('{"as_of": "2026-12-07", SECRET\n')
    with caplog.at_level(logging.WARNING):
        assert load_latest_advice(str(tmp_path)) is None
    assert "malformed" in caplog.text
    assert "SECRET" not in caplog.text


def test_failed_remote_fetch_is_not_cached(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from adapters.visualization import advisor_view

    advisor_view._cached_fetch.clear()
    state = {"fail": True}

    def flaky(url: str, headers: dict[str, str]) -> str:
        if state["fail"]:
            raise OSError("503")
        return json.dumps(_row(key="ok")) + "\n"

    monkeypatch.setattr(advisor_view, "_http_fetch", flaky)
    with caplog.at_level(logging.WARNING):
        assert load_latest_advice(None, token="tok") is None
    assert "fetch failed" in caplog.text
    assert "Bearer" not in caplog.text
    state["fail"] = False
    got = load_latest_advice(None, token="tok")
    assert got is not None and got[0]["key"] == "ok"
    advisor_view._cached_fetch.clear()


# --- owner-only gate (hosted app must never show the real book by default) ---


class _St:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def subheader(self, text: str) -> None:
        self.calls.append(("subheader", text))

    def caption(self, text: str) -> None:
        self.calls.append(("caption", text))


def test_owner_view_allowed_local_or_owner_secret() -> None:
    from adapters.visualization.advisor_view import owner_view_allowed

    assert owner_view_allowed(is_local=lambda: True, owner_mode=lambda: None)
    assert owner_view_allowed(is_local=lambda: False, owner_mode=lambda: "1")
    assert not owner_view_allowed(is_local=lambda: False, owner_mode=lambda: None)
    assert not owner_view_allowed(is_local=lambda: False, owner_mode=lambda: "0")
    assert not owner_view_allowed(is_local=lambda: False, owner_mode=lambda: "true")


def test_hosted_without_owner_mode_never_reads_ledger(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from adapters.visualization import advisor_view

    fake = _St()
    monkeypatch.setattr(advisor_view, "st", fake)
    monkeypatch.setattr(advisor_view, "is_local_runtime", lambda: False)
    monkeypatch.setattr(advisor_view, "_owner_mode_secret", lambda: None)
    monkeypatch.setattr(advisor_view, "_secret_token", lambda: "tok")

    def boom(*a: object, **k: object) -> object:
        raise AssertionError("ledger must not be read on the hosted app")

    monkeypatch.setattr(advisor_view, "load_latest_advice", boom)
    advisor_view.render_advisor_from_environment()
    assert ("caption", "Private ledger not connected (owner-only)") in fake.calls


def test_owner_mode_secret_reads_ledger(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from adapters.visualization import advisor_view

    _write(tmp_path, [_row(key="b")])
    monkeypatch.setenv("RI_PRIVATE_LEDGER", str(tmp_path))
    monkeypatch.setattr(advisor_view, "is_local_runtime", lambda: False)
    monkeypatch.setattr(advisor_view, "_owner_mode_secret", lambda: "1")
    seen: dict[str, object] = {}
    monkeypatch.setattr(
        advisor_view,
        "render_advisor_section",
        lambda items, explainers=None: seen.update(items=items),
    )
    advisor_view.render_advisor_from_environment()
    items = seen["items"]
    assert isinstance(items, list) and items[0]["key"] == "b"
