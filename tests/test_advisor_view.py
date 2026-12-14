from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest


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


def test_malformed_ledger_returns_none_and_warns(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from adapters.visualization.advisor_view import load_open_items

    (tmp_path / "advice.jsonl").write_text('{"as_of": "2026-12-07", SECRET\n')
    with caplog.at_level(logging.WARNING):
        assert load_open_items(str(tmp_path), "2026-12") is None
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
        if url.endswith("/advice.jsonl"):
            return json.dumps(_row(key="ok")) + "\n"
        return ""

    monkeypatch.setattr(advisor_view, "_http_fetch", flaky)
    with caplog.at_level(logging.WARNING):
        assert advisor_view.load_open_items(None, "2026-12", token="tok") is None
    assert "fetch failed" in caplog.text
    assert "Bearer" not in caplog.text
    state["fail"] = False
    got = advisor_view.load_open_items(None, "2026-12", token="tok")
    assert got is not None and got[0]["key"] == "ok"
    advisor_view._cached_fetch.clear()


# --- owner-only gate (hosted app must never show the real book by default) ---


def test_owner_view_allowed_local_or_owner_secret() -> None:
    from adapters.visualization.advisor_view import owner_view_allowed

    assert owner_view_allowed(is_local=lambda: True, owner_mode=lambda: None)
    assert owner_view_allowed(is_local=lambda: False, owner_mode=lambda: "1")
    assert not owner_view_allowed(is_local=lambda: False, owner_mode=lambda: None)
    assert not owner_view_allowed(is_local=lambda: False, owner_mode=lambda: "0")
    assert not owner_view_allowed(is_local=lambda: False, owner_mode=lambda: "true")


def test_hosted_without_owner_mode_never_reads_ledger(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from adapters.visualization import advisor_view

    _write(tmp_path, [_row(key="2026-12-07|trim|AAPL|RRSP")])
    monkeypatch.setenv("RI_PRIVATE_LEDGER", str(tmp_path))
    monkeypatch.setattr(advisor_view, "is_local_runtime", lambda: False)
    monkeypatch.setattr(advisor_view, "_owner_mode_secret", lambda: None)
    monkeypatch.setattr(advisor_view, "_secret_token", lambda: "tok")
    assert advisor_view.ledger_source() == (None, None)

    def boom(*a: object, **k: object) -> object:
        raise AssertionError("ledger must not be read on the hosted app")

    monkeypatch.setattr(advisor_view, "load_open_items", boom)
    rows, mode = advisor_view.resolve_act_on(False, None, None, None, "2026-12")
    assert mode == "Preview — ledger not connected, nothing logged"


def test_owner_mode_secret_reads_ledger(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from adapters.visualization import advisor_view

    _write(tmp_path, [_row(key="2026-12-07|trim|AAPL|RRSP")])
    monkeypatch.setenv("RI_PRIVATE_LEDGER", str(tmp_path))
    monkeypatch.setattr(advisor_view, "is_local_runtime", lambda: False)
    monkeypatch.setattr(advisor_view, "_owner_mode_secret", lambda: "1")
    monkeypatch.setattr(advisor_view, "_secret_token", lambda: None)
    local, token = advisor_view.ledger_source()
    assert local == str(tmp_path) and token is None
    rows, mode = advisor_view.resolve_act_on(False, None, local, token, "2026-12")
    assert rows[0].kind == "trim"
    assert mode == "Logged to your private ledger"


def test_ledger_source_without_local_ledger_uses_token_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from adapters.visualization import advisor_view

    monkeypatch.setenv("RI_PRIVATE_LEDGER", str(tmp_path / "absent"))
    monkeypatch.setattr(advisor_view, "is_local_runtime", lambda: True)
    monkeypatch.setattr(advisor_view, "_secret_token", lambda: "tok")
    assert advisor_view.ledger_source() == (None, "tok")


# --- open items in the app (not only the latest as_of rows) ------------------


def test_load_open_items_local_excludes_decided_and_expired_glide(
    tmp_path: Path,
) -> None:
    from adapters.visualization.advisor_view import load_open_items

    _write(
        tmp_path,
        [
            _row(key="old-trim", as_of="2026-11-02"),
            _row(key="decided", as_of="2026-11-02"),
            _row(key="old-glide", kind="glide", as_of="2026-11-02"),
            _row(key="new-glide", kind="glide", as_of="2026-12-07"),
            _row(key="stop", kind="stop_adding", as_of="2026-12-07"),
        ],
    )
    (tmp_path / "decisions.jsonl").write_text(
        json.dumps({"key": "decided|decision", "advice_key": "decided"}) + "\n"
    )
    got = load_open_items(str(tmp_path), "2026-12")
    assert got is not None
    assert [r["key"] for r in got] == ["old-trim", "new-glide"]


def test_load_open_items_remote_tolerates_missing_files() -> None:
    import io
    import urllib.error

    from adapters.visualization.advisor_view import load_open_items

    def fake(url: str, headers: dict[str, str]) -> str:
        if url.endswith("/advice.jsonl"):
            return json.dumps(_row(key="t")) + "\n"
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO())  # type: ignore[arg-type]

    got = load_open_items(None, "2026-12", repo="o/r", token="tok", fetch=fake)
    assert got is not None and [r["key"] for r in got] == ["t"]


def test_load_open_items_unreachable_returns_none() -> None:
    from adapters.visualization.advisor_view import load_open_items

    def boom(url: str, headers: dict[str, str]) -> str:
        raise OSError("down")

    assert load_open_items(None, "2026-12", token="t", fetch=boom) is None
    assert load_open_items(None, "2026-12") is None


# --- Act on section ----------------------------------------------------------


def _act_items() -> list[dict[str, object]]:
    return [
        _row(key="2026-12-13|trim|AMD|TFSA", ticker="AMD", amount_cad=900.0),
        _row(
            key="2026-12-13|route|2026-12-13|trim|AMD|TFSA",
            kind="route",
            ticker="VOO",
            account_type="TFSA",
            amount_cad=900.0,
        ),
        _row(
            key="2026-12-13|trim|MU|TFSA",
            ticker="MU",
            account_type="TFSA",
            shares=5.04,
            amount_cad=5500.0,
            reason="MU is 22.0% of the book (hard limit 15%).",
        ),
        _row(
            key="2026-12-13|route|2026-12-13|trim|MU|TFSA",
            kind="route",
            ticker="VOO",
            account_type="TFSA",
            amount_cad=5500.0,
        ),
        _row(
            key="2026-12-13|stop_adding|MU|None",
            kind="stop_adding",
            ticker="MU",
            shares=None,
            amount_cad=None,
            reason="MU is 16.5% of the book (soft limit 10%); stop adding.",
        ),
        _row(
            key="2026-12-13|stop_adding|Information Technology|None",
            kind="stop_adding",
            ticker=None,
            sector="Information Technology",
            shares=None,
            amount_cad=None,
            reason="Information Technology is 45.0% of the book (soft limit 20%).",
        ),
    ]


def test_voided_trim_and_its_route_are_hidden() -> None:
    from adapters.visualization.advisor_view import act_on_rows

    rows = act_on_rows(_act_items(), {"2026-12-13|trim|AMD|TFSA"}, logged=True)
    trims = [r for r in rows if r.kind == "trim"]
    assert [r.headline for r in trims] == ["Trim MU ~5.0 sh in TFSA (≈$5,500)"]
    assert trims[0].routes == ("→ VOO in TFSA (≈$5,500)",)
    assert len(rows) == 3
    blob = json.dumps([r.__dict__ for r in rows], default=str)
    assert "|" not in blob
    assert "AMD" not in blob


def test_headlines_and_order() -> None:
    from adapters.visualization.advisor_view import act_on_rows

    rows = act_on_rows(_act_items(), set(), logged=False)
    assert [r.headline for r in rows] == [
        "Trim AMD ~3.5 sh in RRSP (≈$900)",
        "Trim MU ~5.0 sh in TFSA (≈$5,500)",
        "Stop adding: MU (16.5%)",
        "Stop adding: Information Technology (45.0%)",
    ]
    assert rows[2].why.startswith("MU is 16.5%")
    assert rows[0].logged is False


def test_zero_amount_route_dropped() -> None:
    from adapters.visualization.advisor_view import act_on_rows

    items = [
        _row(key="2026-12-13|trim|MU|TFSA", ticker="MU", account_type="TFSA"),
        _row(
            key="2026-12-13|route|2026-12-13|trim|MU|TFSA",
            kind="route",
            ticker="VOO",
            amount_cad=0,
        ),
    ]
    rows = act_on_rows(items, set(), logged=True)
    assert len(rows) == 1 and rows[0].routes == ()


def test_act_on_count_counts_trim_stop_adding_and_glide() -> None:
    from adapters.visualization.advisor_view import act_on_count, act_on_rows

    rows = act_on_rows(
        _act_items() + [_row(key="2026-12-13|glide|X|None", kind="glide")],
        set(),
        logged=True,
    )
    assert act_on_count(rows) == 5  # trim + stop_adding + glide (R10a)


def test_load_voided_keys_local_and_missing(tmp_path: Path) -> None:
    from adapters.visualization.advisor_view import load_voided_keys

    _write(tmp_path, [_row(key="a")])
    (tmp_path / "closures.jsonl").write_text(
        json.dumps({"advice_key": "a", "reason": "void"})
        + "\n"
        + json.dumps({"advice_key": "b", "reason": "expired"})
        + "\n"
    )
    assert load_voided_keys(str(tmp_path), None) == {"a"}
    assert load_voided_keys(None, None) == set()


class _Review:
    def __init__(self, advice: list[dict[str, object]]) -> None:
        self.preview_advice = tuple(advice)


def test_sample_never_reads_ledger(monkeypatch: pytest.MonkeyPatch) -> None:
    from adapters.visualization import advisor_view

    def boom(*a: object, **k: object) -> object:
        raise AssertionError("sample must not read the ledger")

    monkeypatch.setattr(advisor_view, "load_open_items", boom)
    monkeypatch.setattr(advisor_view, "load_voided_keys", boom)
    monkeypatch.setattr(advisor_view, "owner_view_allowed", lambda *a, **k: True)
    rows, mode = advisor_view.resolve_act_on(
        True, _Review(_act_items()), "/x", "tok", "2026-12"  # type: ignore[arg-type]
    )
    assert mode == "Sample book — illustration, nothing logged"
    assert len(rows) == 4 and not rows[0].logged


def test_owner_ledger_unreachable_falls_back_to_preview(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from adapters.visualization import advisor_view

    (tmp_path / "advice.jsonl").write_text("{not json\n")
    monkeypatch.setattr(advisor_view, "owner_view_allowed", lambda *a, **k: True)
    rows, mode = advisor_view.resolve_act_on(
        False, _Review(_act_items()), str(tmp_path), None, "2026-12"  # type: ignore[arg-type]
    )
    assert mode == "Preview — ledger not connected, nothing logged"
    assert len(rows) == 4 and not rows[0].logged


def test_owner_ledger_connected_uses_ledger_and_hides_voided(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from adapters.visualization import advisor_view

    _write(tmp_path, _act_items())
    (tmp_path / "closures.jsonl").write_text(
        json.dumps({"advice_key": "2026-12-13|trim|AMD|TFSA", "reason": "void"}) + "\n"
    )
    monkeypatch.setattr(advisor_view, "owner_view_allowed", lambda *a, **k: True)
    rows, mode = advisor_view.resolve_act_on(
        False, _Review([]), str(tmp_path), None, "2026-12"  # type: ignore[arg-type]
    )
    assert mode == "Logged to your private ledger"
    assert all(r.logged for r in rows)
    assert not any("AMD" in r.headline for r in rows)


def test_non_owner_uploaded_book_uses_preview(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from adapters.visualization import advisor_view

    monkeypatch.setattr(advisor_view, "owner_view_allowed", lambda *a, **k: False)

    def boom(*a: object, **k: object) -> object:
        raise AssertionError("non-owner must not read the ledger")

    monkeypatch.setattr(advisor_view, "load_open_items", boom)
    rows, mode = advisor_view.resolve_act_on(
        False, _Review(_act_items()), "/x", "tok", "2026-12"  # type: ignore[arg-type]
    )
    assert mode == "Preview — ledger not connected, nothing logged"
    assert len(rows) == 4


def test_resolve_without_review_and_no_ledger() -> None:
    from adapters.visualization import advisor_view

    rows, mode = advisor_view.resolve_act_on(True, None, None, None, "2026-12")
    assert rows == [] and mode.startswith("Sample book")


def test_render_act_on_lists_headlines_routes_and_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from adapters.visualization import advisor_view

    calls: list[tuple[str, str]] = []

    class _Ui:
        def caption(self, t: str) -> None:
            calls.append(("caption", t))

        def markdown(self, t: str, unsafe_allow_html: bool = False) -> None:
            calls.append(("markdown", t))

        def write(self, t: str) -> None:
            calls.append(("write", t))

        def expander(self, t: str) -> "_Ui":
            calls.append(("expander", t))
            return self

        def __enter__(self) -> "_Ui":
            return self

        def __exit__(self, *a: object) -> None:
            return None

    monkeypatch.setattr(advisor_view, "st", _Ui())
    rows = advisor_view.act_on_rows(_act_items(), set(), False, {})
    advisor_view.render_act_on(rows, advisor_view.MODE_PREVIEW)
    assert calls[0] == ("caption", advisor_view.MODE_PREVIEW)
    assert ("markdown", "**Trim MU ~5.0 sh in TFSA (≈$5,500)**") in calls
    assert any("→ VOO in TFSA" in t for k, t in calls if k == "markdown")
    calls.clear()
    advisor_view.render_act_on([], advisor_view.MODE_SAMPLE)
    assert ("caption", "Nothing to act on this week.") in calls


def test_review_items_never_reach_act_on() -> None:
    """R10: trend-derived "review" flags are not Act on items."""
    from adapters.visualization.advisor_view import act_on_count, act_on_rows

    review = _row(
        key="2026-12-13|review|AAPL|None",
        kind="review",
        ticker="AAPL",
        reason="AAPL has a sell-side risk flag (TRIM); review the position.",
    )
    glide = _row(
        key="2026-12-13|glide|NVDA|None",
        kind="glide",
        ticker="NVDA",
        reason="NVDA (REVIEW/TRIM) is a candidate to fund the Core while Core "
        "is below target.",
        explainer="glide",
    )
    explainers = {"glide": {"what": "Flagged (REDUCE) names fund the core."}}
    rows = act_on_rows(
        _act_items() + [review, glide], set(), logged=False, explainers=explainers
    )
    assert {r.kind for r in rows} == {"trim", "stop_adding", "glide"}
    assert not any(r.headline.startswith("Review ") for r in rows)
    for r in rows:
        shown = f"{r.headline} {r.why} {r.explainer} {' '.join(r.routes)}"
        for token in ("(TRIM)", "(REVIEW)", "(REDUCE)", "(HOLD)", "(ADD_OK)"):
            assert token not in shown, (token, shown)
        assert "REVIEW/TRIM" not in shown
    # glide counts as an Act on row (R10a): 3 trims/stop-adding + 1 glide
    assert act_on_count(rows) == 5


def test_glide_headline_built_from_fields() -> None:
    from adapters.visualization.advisor_view import act_on_rows

    with_tier = _row(
        key="g1", kind="glide", ticker="NVDA", tier="Moonshot", amount_cad=551.19
    )
    sector_only = _row(
        key="g2",
        kind="glide",
        ticker="GOOGL",
        sector="Communication Services",
        amount_cad=None,
    )
    rows = act_on_rows([with_tier, sector_only], set(), logged=False)
    heads = [r.headline for r in rows]
    assert heads[0] == "Glide NVDA: Moonshot tier above target (≈$551)"
    assert heads[1] == (
        "Glide GOOGL: Communication Services, a candidate to fund Core "
        "while it is below target"
    )
    assert "≈" not in heads[1]


def test_act_on_rows_carry_weight_and_the_limits_that_apply() -> None:
    from adapters.visualization.advisor_view import act_on_rows, limit_bar_html

    items = [
        {
            "key": "k1",
            "kind": "stop_adding",
            "ticker": "AAPL",
            "sector": None,
            "reason": "AAPL is 12.1% of the book (soft limit 10%); stop adding.",
        },
        {
            "key": "k2",
            "kind": "trim",
            "ticker": "MU",
            "sector": "Information Technology",
            "shares": 5.0,
            "amount_cad": 5476.0,
            "account_type": "TFSA",
            "reason": "Information Technology is 48.0% of the book (hard limit 35%); "
            "trim one third of the excess.",
        },
        {"key": "k3", "kind": "glide", "ticker": "SOUN", "reason": "candidate"},
    ]
    rows = {
        r.headline.split()[1].rstrip(":"): r for r in act_on_rows(items, set(), True)
    }
    aapl = next(r for r in rows.values() if "AAPL" in r.headline)
    mu = next(r for r in rows.values() if "MU" in r.headline)
    soun = next(r for r in rows.values() if "SOUN" in r.headline)
    assert (aapl.weight, aapl.soft, aapl.hard) == (0.121, 0.10, 0.20)
    assert (mu.weight, mu.soft, mu.hard) == (0.48, 0.20, 0.35)
    assert soun.weight is None and limit_bar_html(soun) == ""
    bar = limit_bar_html(aapl)
    assert 'data-chart="limit"' in bar and "AAPL 12.1% of book" in bar
    assert "Information Technology 48.0% of book" in limit_bar_html(mu)
    assert "soft 10%" in bar and "hard 20%" in bar


def test_moonshot_stop_adding_bar_uses_the_moonshot_cap_not_stock_limits() -> None:
    from adapters.visualization.advisor_view import act_on_rows, limit_bar_html

    item = {
        "key": "m1",
        "kind": "stop_adding",
        "ticker": "SOUN",
        "sector": None,
        "reason": "SOUN is 4.0% of the book (moonshot name max 3%); stop adding.",
    }
    (row,) = act_on_rows([item], set(), True)
    assert (row.weight, row.soft, row.hard) == (0.04, None, 0.03)
    bar = limit_bar_html(row)
    assert "max 3%" in bar and "soft" not in bar


def test_reason_without_a_known_limit_draws_no_bar() -> None:
    from adapters.visualization.advisor_view import act_on_rows, limit_bar_html

    item = {
        "key": "x",
        "kind": "stop_adding",
        "ticker": "Q",
        "reason": "Q is 5.0% of the book.",
    }
    (row,) = act_on_rows([item], set(), True)
    assert row.weight is None and limit_bar_html(row) == ""


def test_limit_bar_weight_label_sits_above_the_bar_not_on_the_ticks() -> None:
    from adapters.visualization.advisor_view import ActOnRow, limit_bar_html

    row = ActOnRow("h", "", "", (), True, "stop_adding", 0.121, 0.10, 0.20, "AAPL")
    bar = limit_bar_html(row)
    label = bar[bar.rindex("AAPL 12.1%") - 160 : bar.rindex("AAPL 12.1%")]
    assert "top:0" in label
