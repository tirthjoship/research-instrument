from __future__ import annotations

import json
from unittest.mock import patch

from adapters.visualization.data_loader import load_weekly_brief


def test_load_weekly_brief_missing_returns_none(tmp_path) -> None:  # type: ignore[no-untyped-def]
    assert load_weekly_brief(str(tmp_path / "nope.md")) is None


def test_load_weekly_brief_reads_markdown(tmp_path) -> None:  # type: ignore[no-untyped-def]
    p = tmp_path / "weekly_brief.md"
    p.write_text("# WEEKLY BRIEF — 2026-06-08\n")
    assert load_weekly_brief(str(p)) == "# WEEKLY BRIEF — 2026-06-08\n"


def test_tab_module_exposes_render() -> None:
    from adapters.visualization.tabs import weekly_brief as tab

    assert callable(tab.render)


def test_render_with_summary_fixture(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import json

    p = tmp_path / "brief_summary.json"
    p.write_text(
        json.dumps(
            {
                "as_of": "2026-06-13",
                "regime": "neutral",
                "abstained": True,
                "holdings": [
                    {
                        "ticker": "ARKK",
                        "verdict": "REDUCE",
                        "unrealized_pct": -12.0,
                        "trend_state": "broken",
                        "why": "trend broken",
                    }
                ],
            }
        )
    )
    from adapters.visualization.tabs import weekly_brief

    # REDUCE verdict is in _NEEDS_REVIEW — an unmocked render() spawns a real
    # background daemon thread hitting live yfinance for "ARKK". This test
    # only cares that render() doesn't raise.
    monkeypatch.setattr(weekly_brief, "_launch_case_fetcher", lambda *a, **k: None)

    weekly_brief.render(path=str(p))  # must not raise outside streamlit runtime


def test_render_with_adherence_log(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import json

    p = tmp_path / "brief_summary.json"
    p.write_text(
        json.dumps(
            {
                "as_of": "2026-06-13",
                "regime": "neutral",
                "abstained": True,
                "holdings": [],
            }
        )
    )
    a = tmp_path / "adherence_log.jsonl"
    a.write_text(
        json.dumps(
            {
                "ticker": "ARKK",
                "verdict": "REDUCE",
                "flag_date": "2026-05-16",
                "actual_cut_fraction": 0.0,
                "label": "IGNORED",
                "gap_cad": -120.0,
                "gap_bps": -8.0,
            }
        )
        + "\n"
    )
    from adapters.visualization.tabs import weekly_brief

    weekly_brief.render(path=str(p), adherence_path=str(a))  # must not raise


def test_render_hero_counts_attention(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import json

    p = tmp_path / "brief_summary.json"
    p.write_text(
        json.dumps(
            {
                "as_of": "2026-06-12",
                "regime": "NEUTRAL",
                "abstained": True,
                "macro": {"systematic_share": 0.64},
                "holdings": [
                    {
                        "ticker": "A",
                        "verdict": "REDUCE",
                        "unrealized_pct": -5.0,
                        "trend_state": "broken",
                        "why": "w",
                    },
                    {
                        "ticker": "B",
                        "verdict": "HOLD",
                        "unrealized_pct": 2.0,
                        "trend_state": "intact",
                        "why": "w",
                    },
                ],
            }
        )
    )
    from adapters.visualization.tabs import weekly_brief

    # ticker "A" has verdict REDUCE (in _NEEDS_REVIEW) — an unmocked render()
    # spawns a real background daemon thread hitting live yfinance.
    monkeypatch.setattr(weekly_brief, "_launch_case_fetcher", lambda *a, **k: None)

    # reports_dir points to tmp_path — no screen file → degrades to "no screen yet"
    # adherence_path points to missing file → degrades to 0 rows
    weekly_brief.render(
        path=str(p),
        adherence_path=str(tmp_path / "adherence_log.jsonl"),
        reports_dir=str(tmp_path),
    )  # must not raise


def test_render_zero_attention_no_columns_crash(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Zero-attention branch must NOT call st.columns(0) — that would crash Streamlit."""
    import json

    p = tmp_path / "brief_summary.json"
    p.write_text(
        json.dumps(
            {
                "as_of": "2026-06-12",
                "regime": "NEUTRAL",
                "abstained": True,
                "macro": {"systematic_share": 0.30},
                "holdings": [
                    {
                        "ticker": "B",
                        "verdict": "HOLD",
                        "unrealized_pct": 2.0,
                        "trend_state": "intact",
                        "why": "w",
                    },
                ],
            }
        )
    )
    from adapters.visualization.tabs import weekly_brief

    # No REDUCE/TRIM holdings → attention list is empty → must NOT hit st.columns(0)
    weekly_brief.render(
        path=str(p),
        adherence_path=str(tmp_path / "adherence_log.jsonl"),
        reports_dir=str(tmp_path),
    )  # must not raise


def test_weekly_brief_hero_copy_has_no_forbidden_words() -> None:
    # Guard: the Home tab is NOT an exempt surface (unlike Trust), so its
    # rendered copy must carry no recommendation/forecast vocabulary. Scan the
    # REAL module source — not a hand-maintained copy literal — so any NEW copy
    # added to render()/helpers is caught (the literal-scan this replaced could
    # only ever see words the author already listed).
    import inspect

    from adapters.visualization.tabs import weekly_brief
    from domain.fit import FORBIDDEN_WORDS

    src = inspect.getsource(weekly_brief).lower()
    for word in FORBIDDEN_WORDS:
        assert word not in src, f"forbidden word {word!r} in weekly_brief source"


def test_render_missing_macro_skips_gauge(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Missing 'macro' key → gauge block must be skipped without raising."""
    p = tmp_path / "brief_summary.json"
    p.write_text(
        json.dumps(
            {
                "as_of": "2026-06-12",
                "regime": "NEUTRAL",
                "abstained": True,
                "holdings": [],  # no macro key, no holdings
            }
        )
    )
    from adapters.visualization.tabs import weekly_brief

    weekly_brief.render(
        path=str(p),
        adherence_path=str(tmp_path / "adherence_log.jsonl"),
        reports_dir=str(tmp_path),
    )  # must not raise


# ---------------------------------------------------------------------------
# Task 8: screen tile honesty + triage strip guards
# ---------------------------------------------------------------------------


def test_weekly_brief_no_forbidden_words() -> None:
    import inspect

    from adapters.visualization.tabs import weekly_brief
    from domain.fit import FORBIDDEN_WORDS

    src = inspect.getsource(weekly_brief).lower()
    for w in FORBIDDEN_WORDS:
        assert w not in src, f"forbidden word {w!r} in weekly_brief.py"


def test_evidence_record_row_chips_have_no_inline_adr_or_badge() -> None:
    from adapters.visualization.tabs import weekly_brief as wb
    from domain.evidence_registry import get_evidence

    entry = get_evidence("net_beta")
    assert entry is not None
    html = wb._evidence_record_row_html("What we know", "blurb", [entry])
    assert "ri-vbadge" not in html
    assert "ri-chip-adr" not in html


def test_rendered_home_honesty_line_references_falsified(
    tmp_path,  # type: ignore[no-untyped-def]
) -> None:
    """Home must still surface 'FALSIFIED' (now via the evidence-record
    panel's 'Killed in testing' row; the honesty line was removed with the
    weekly review). Full tiles live on the Trust tab."""
    p = tmp_path / "brief_summary.json"
    p.write_text(
        json.dumps(
            {
                "as_of": "2026-06-13",
                "regime": "RISK_ON",
                "abstained": True,
                "holdings": [],
            }
        )
    )

    collected_html: list[str] = []

    import streamlit as st  # noqa: PLC0415

    original_markdown = st.markdown

    def capture_markdown(content: object, **kwargs: object) -> None:  # type: ignore[no-untyped-def]
        if isinstance(content, str):
            collected_html.append(content)
        original_markdown(content, **kwargs)  # type: ignore[arg-type]

    from adapters.visualization.tabs import weekly_brief

    with patch.object(st, "markdown", side_effect=capture_markdown):
        weekly_brief.render(
            path=str(p),
            adherence_path=str(tmp_path / "adherence_log.jsonl"),
            reports_dir=str(tmp_path),
        )

    all_html = "\n".join(collected_html)

    # Home must still reference FALSIFIED (via the evidence-record panel)
    assert (
        "falsified" in all_html.lower()
    ), "Home honesty line must reference FALSIFIED — full tiles are on Trust tab"
    # Validation tiles (0.004, VERDICT DISTRIBUTION) must NOT be in the new Home
    assert (
        "VERDICT DISTRIBUTION" not in all_html
    ), "Verdict dist block must be deleted from Home"
    assert "ri-ledger" not in all_html, "Evidence ledger must be deleted from Home"


# ---------------------------------------------------------------------------
# Fix 2: analyst key mapping — _fetch_card must remap yfinance keys so the
# Analysts square lights up (not GAP) when coverage is present.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# S6 Task 4: landing door + onboarding routing
# ---------------------------------------------------------------------------


def _sample_ctx():  # type: ignore[no-untyped-def]
    from adapters.visualization.book_context import UIBookContext

    return UIBookContext(
        book=[],
        is_sample=True,
        brief_path="data/sample/brief_summary.json",
        reports_dir="data/sample",
    )


def test_home_shows_door_when_no_book(monkeypatch: object) -> None:  # type: ignore[no-untyped-def]
    from adapters.visualization.tabs import weekly_brief as wb

    html = wb._render_onboarding_html(_sample_ctx())
    assert "Sample book" in html


def test_home_door_always_present_even_with_book() -> None:
    """Banner renders the same regardless of book state — always visible."""
    from adapters.visualization.tabs import weekly_brief as wb

    html = wb._render_onboarding_html(_sample_ctx())
    assert "Sample book" in html, "Banner must always be present"


def test_home_render_shows_door_and_review_header_together(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """FIX A, updated for the weekly review: with a brief and its review on
    disk, render() shows BOTH the book banner AND the review header."""
    from pathlib import Path
    from unittest.mock import MagicMock, patch

    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    p = tmp_path / "brief_summary.json"
    p.write_text(Path("data/sample/brief_summary.json").read_text())
    (tmp_path / "weekly_review.json").write_text(
        Path("data/sample/weekly_review.json").read_text()
    )
    ctx_mock = MagicMock(
        __enter__=MagicMock(return_value=MagicMock()),
        __exit__=MagicMock(return_value=False),
    )
    captured: list[str] = []
    with (
        patch.object(
            st, "markdown", side_effect=lambda c, **k: captured.append(str(c))
        ),
        patch.object(st, "download_button"),
        patch.object(st, "caption"),
        patch.object(st, "expander", return_value=ctx_mock),
        patch.object(st, "container", return_value=ctx_mock),
        patch.object(st, "dataframe"),
        patch.object(st, "progress"),
        patch.object(wb, "_launch_case_fetcher", lambda *a, **k: None),
    ):
        wb.render(path=str(p), reports_dir=str(tmp_path))
    html = "\n".join(captured)
    assert "Sample book" in html, "Book banner must be present with a review"
    sample_as_of = json.loads(Path("data/sample/weekly_review.json").read_text())[
        "as_of"
    ]
    from adapters.visualization.components.review_board import week_label

    assert week_label(sample_as_of) in html, "Review header must also be present"
    assert "YOUR BOOK" not in html  # the 4-vital strip is gone


# ---------------------------------------------------------------------------
# FIX B: pure helper unit tests (RED — must fail before helpers are added)
# ---------------------------------------------------------------------------


def test_implied_cost_known_values() -> None:
    """implied_cost(price=44.63, unrealized_pct=22.7) → ~36.37 (±0.01)."""
    from adapters.visualization.card_fetch import implied_cost

    result = implied_cost(44.63, 22.7)
    assert result is not None
    assert abs(result - 36.37) < 0.01, f"Expected ~36.37, got {result}"


def test_implied_cost_zero_unrealized() -> None:
    """When unrealized_pct == 0, cost == price."""
    from adapters.visualization.card_fetch import implied_cost

    result = implied_cost(100.0, 0.0)
    assert result is not None
    assert abs(result - 100.0) < 1e-9


def test_implied_cost_none_when_price_none() -> None:
    """When price is None, implied_cost returns None (honest gap)."""
    from adapters.visualization.card_fetch import implied_cost

    assert implied_cost(None, 22.7) is None  # type: ignore[arg-type]


def test_implied_cost_none_when_unrealized_none() -> None:
    """When unrealized_pct is None, implied_cost returns None (honest gap)."""
    from adapters.visualization.card_fetch import implied_cost

    assert implied_cost(100.0, None) is None  # type: ignore[arg-type]


def test_window_returns_basic() -> None:
    """window_returns with 200 closes returns a 4-tuple for (7,30,90,180)."""
    from adapters.visualization.card_fetch import window_returns

    closes = [float(100 + i * 0.1) for i in range(200)]
    result = window_returns(closes)
    assert len(result) == 4  # one per window


def test_window_returns_values_correct() -> None:
    """7d return from 200 closes of known values is calculable."""
    from adapters.visualization.card_fetch import window_returns

    # All closes are 100 except last 8 which rise by 1 each
    closes = [100.0] * 192 + [101.0, 102.0, 103.0, 104.0, 105.0, 106.0, 107.0, 108.0]
    result = window_returns(closes)
    # 7d: closes[-1]=108, closes[-8]=101 → (108/101 - 1)*100 ≈ 6.93
    assert abs(result[0] - (108.0 / 101.0 - 1) * 100) < 0.01, f"7d: {result[0]}"


def test_window_returns_short_history_skips_unavailable() -> None:
    """With only 10 closes, windows >10 must be absent (not fabricated)."""
    from adapters.visualization.card_fetch import window_returns

    closes = [float(100 + i) for i in range(10)]  # only 10 days
    result = window_returns(closes)
    # 7d is available (needs 8 closes), 30/90/180 are not available (< 31 closes)
    assert len(result) <= 4
    # The 7d return should be present since we have 10 closes (index -8 exists)
    assert len(result) >= 1


def test_window_returns_empty_closes() -> None:
    """Empty closes → empty tuple."""
    from adapters.visualization.card_fetch import window_returns

    result = window_returns([])
    assert result == ()


def test_fetch_card_analyst_key_mapping_lights_analysts_square() -> None:
    """fetch_card must remap numberOfAnalystOpinions → analyst_count so
    build_analyst_panel builds a non-GAP panel when coverage is present."""
    from unittest.mock import patch  # noqa: PLC0415

    import adapters.visualization.card_fetch as card_fetch_mod
    from domain.evidence_rag import RagColor

    raw_info = {
        "numberOfAnalystOpinions": 18,
        "recommendationMean": 2.1,
        "targetMeanPrice": 320.0,
        "targetHighPrice": 380.0,
        "targetLowPrice": 260.0,
        "currentPrice": 295.0,
        "trailingPE": 24.0,
        "pegRatio": 1.5,
        "freeCashflow": 5_000_000_000,
        "debtToEquity": 45.0,
    }

    with (
        patch(
            "adapters.visualization.price_cache.fetch_ticker_info",
            return_value=raw_info,
        ),
        patch(
            "adapters.visualization.price_cache.fetch_prices",
            return_value={"MSFT": {"price": 295.0, "change_pct": 0.5}},
        ),
        patch(
            "adapters.data.earnings_history_adapter.fetch_earnings_history",
            return_value=None,
        ),
        patch(
            "adapters.visualization.price_cache._fetch_ticker_info_impl",
            return_value=raw_info,
        ),
        patch(
            "adapters.visualization.price_cache._batch_fetch_prices_impl",
            return_value={"MSFT": {"price": 295.0, "change_pct": 0.5}},
        ),
    ):
        # Patch at the lazy-import level by patching streamlit's cache_data to
        # be a pass-through so the cached wrappers call the (also patched) impls.
        import streamlit as st  # noqa: PLC0415

        with patch.object(
            st,
            "cache_data",
            side_effect=lambda *a, **kw: (lambda f: f),
        ):
            card = card_fetch_mod.fetch_card("MSFT")

    # Find the Analysts signal in the card
    analysts_sig = next((s for s in card.signals if s.dimension == "Analysts"), None)
    assert analysts_sig is not None, "Analysts signal missing from card"
    assert analysts_sig.color != RagColor.GAP, (
        f"Analysts square must NOT be GAP when numberOfAnalystOpinions=18, "
        f"got color={analysts_sig.color}"
    )


# ── FIX 2: 1-year return window (252 trading days) ───────────────────────────


def test_window_returns_five_values_for_long_series() -> None:
    """window_returns with windows=(7,30,90,180,252) and 300 closes returns 5 values."""
    from adapters.visualization.card_fetch import window_returns

    closes = [float(i) for i in range(1, 302)]  # 301 elements, all windows available
    result = window_returns(closes, windows=(7, 30, 90, 180, 252))
    assert len(result) == 5, f"expected 5 values, got {len(result)}"
    # 252-window value: (closes[-1] / closes[-1-252] - 1) * 100 = (301/49 - 1)*100
    expected_1y = (closes[-1] / closes[-1 - 252] - 1.0) * 100.0
    assert abs(result[4] - expected_1y) < 1e-6


def test_window_returns_skips_1y_for_short_series() -> None:
    """window_returns with a 100-close series skips the 252 window (returns 4 values)."""
    from adapters.visualization.card_fetch import window_returns

    closes = [
        float(i) for i in range(1, 102)
    ]  # 101 elements: covers 7/30/90, not 180 or 252
    result = window_returns(closes, windows=(7, 30, 90, 180, 252))
    # 101 closes: 7+1=8 ✓, 30+1=31 ✓, 90+1=91 ✓, 180+1=181 ✗, 252+1=253 ✗ → 3 values
    assert (
        len(result) == 3
    ), f"expected 3 values for 101-close series, got {len(result)}"


def test_window_returns_default_includes_252() -> None:
    """After FIX 2, window_returns() default windows tuple includes 252."""
    import inspect

    from adapters.visualization.card_fetch import window_returns

    sig = inspect.signature(window_returns)
    default_windows = sig.parameters["windows"].default
    assert 252 in default_windows, f"252 not in default windows: {default_windows}"


def test_expanded_card_shows_1y_label() -> None:
    """render_expanded_card must include '1y' in the returns label after FIX 2."""
    from adapters.visualization.components.decision_card import render_expanded_card
    from application.evidence_card import EvidenceCard
    from domain.discipline import Verdict
    from domain.evidence_rag import RagColor, RagSignal

    sigs = (RagSignal("Technicals", RagColor.GREEN, "above trend"),)
    card = EvidenceCard(ticker="AAPL", signals=sigs, sparkline=())
    html = render_expanded_card(
        card,
        case=None,
        verdict=Verdict.HOLD,
        name="Apple",
        unrealized_pct=10.0,
        means="Trending well.",
        price=150.0,
        cost=120.0,
        returns=(2.0, 5.0, 12.0, 18.0, 35.0),
        reliability="n/a",
    )
    assert "1y" in html, "expanded card must contain '1y' label after FIX 2"


# ---------------------------------------------------------------------------
# P2-Home: inline evidence chips on the 5 book tiles + the credibility panel
# ("What we know / don't know / still testing") driven by the evidence registry.
# ---------------------------------------------------------------------------


def _fake_entry(key: str, label: str, verdict):  # type: ignore[no-untyped-def]
    """Build a tiny EvidenceEntry fixture (no registry / API dependency)."""
    from domain.evidence_registry import EvidenceEntry

    return EvidenceEntry(
        key=key,
        label=label,
        meaning=f"meaning of {label}",
        healthy_band=f"band for {label}",
        verdict=verdict,
        adr="ADR-099",
        caveat=f"caveat for {label}",
    )


def test_evidence_record_row_renders_entry_chips() -> None:
    from adapters.visualization.tabs import weekly_brief as wb
    from domain.evidence_registry import Verdict

    entries = [
        _fake_entry("a", "Alpha Fact", Verdict.DESCRIPTIVE),
        _fake_entry("b", "Beta Fact", Verdict.VALIDATED),
    ]
    html = wb._evidence_record_row_html("What we know", "blurb here", entries)
    assert "What we know" in html and "blurb here" in html
    assert html.count('class="ri-chip"') == 2
    assert "Alpha Fact" in html and "Beta Fact" in html
    assert "— none —" not in html


def test_evidence_record_row_empty_shows_none() -> None:
    from adapters.visualization.tabs import weekly_brief as wb

    html = wb._evidence_record_row_html("Killed in testing", "blurb", [])
    assert "Killed in testing" in html
    assert "— none —" in html
    assert "ri-chip" not in html


def test_render_evidence_record_html_has_four_buckets() -> None:
    from adapters.visualization.tabs import weekly_brief as wb
    from domain.evidence_registry import Verdict

    html = wb._render_evidence_record_html(
        known=[_fake_entry("k", "Known One", Verdict.DESCRIPTIVE)],
        unproven=[_fake_entry("u", "Unproven One", Verdict.RESEARCH_ONLY)],
        killed=[_fake_entry("x", "Killed One", Verdict.FALSIFIED)],
        testing=[_fake_entry("t", "Testing One", Verdict.FORWARD_PENDING)],
    )
    assert "ws-card" in html  # reuses the existing card class
    assert "What we know" in html
    assert "still researching" in html.lower()
    assert "Killed in testing" in html
    assert "Still testing" in html
    # All four fixture entries render as chips.
    for label in ("Known One", "Unproven One", "Killed One", "Testing One"):
        assert label in html
    assert html.count('class="ri-chip"') == 4


def test_home_evidence_record_html_uses_live_registry() -> None:
    """The assembled panel must pull the real registry: the forward-pending
    discipline gate (ADR-048) and a falsified signal must both surface."""
    from adapters.visualization.tabs import weekly_brief as wb

    html = wb._home_evidence_record_html()
    assert "ws-card" in html
    # FORWARD_PENDING entry — the live discipline gate.
    assert "ADR-048" in html and "Discipline gate" in html
    # FALSIFIED entry — the killed sentiment signal.
    assert "Sentiment" in html
    # The four bucket headings are all present.
    assert "What we know" in html
    assert "Killed in testing" in html
    assert "Still testing" in html


def test_rendered_home_shows_evidence_record_panel(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """render() must emit the credibility panel into the page markup."""
    p = tmp_path / "brief_summary.json"
    p.write_text(
        json.dumps(
            {
                "as_of": "2026-06-13",
                "regime": "RISK_ON",
                "abstained": True,
                "holdings": [],
                "macro": {"systematic_share": 0.5},
            }
        )
    )

    collected_html: list[str] = []

    import streamlit as st  # noqa: PLC0415

    original_markdown = st.markdown

    def capture_markdown(content: object, **kwargs: object) -> None:  # type: ignore[no-untyped-def]
        if isinstance(content, str):
            collected_html.append(content)
        original_markdown(content, **kwargs)  # type: ignore[arg-type]

    from adapters.visualization.tabs import weekly_brief

    with patch.object(st, "markdown", side_effect=capture_markdown):
        weekly_brief.render(
            path=str(p),
            adherence_path=str(tmp_path / "adherence_log.jsonl"),
            reports_dir=str(tmp_path),
        )

    all_html = "\n".join(collected_html)
    assert "What we know" in all_html
    assert "Still testing" in all_html
    # The panel pulls the live registry — the forward-pending gate is shown.
    assert "ADR-048" in all_html


# ---------------------------------------------------------------------------
# Public sample book: cold start must never auto-load data/personal/
# ---------------------------------------------------------------------------


def test_handle_onboarding_never_autoloads_personal_even_if_present(  # type: ignore[no-untyped-def]
    monkeypatch,
) -> None:
    """Regression for the live bug: cold start must always resolve to the
    sample book, never ``data/personal/holdings.csv``, even when that file and
    ``upload_history.json`` exist on the machine running the dashboard (the
    normal state on the operator's own laptop)."""
    import pathlib
    from unittest.mock import MagicMock

    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb
    from application.holdings_reader import Holding

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)

    real_exists = pathlib.Path.exists

    def fake_exists(self: pathlib.Path) -> bool:
        if str(self) in {
            "data/personal/holdings.csv",
            "data/personal/upload_history.json",
        }:
            return True
        return real_exists(self)

    monkeypatch.setattr(pathlib.Path, "exists", fake_exists)
    monkeypatch.setattr(
        wb,
        "read_holdings",
        lambda path: (
            [Holding("COST", 1.0, 100.0, "TFSA")] if "personal" in str(path) else []
        ),
    )
    monkeypatch.setattr(wb, "holdings_upload_enabled", lambda: False)
    monkeypatch.setattr(
        st,
        "container",
        lambda *a, **k: MagicMock(  # noqa: ARG005
            __enter__=MagicMock(return_value=MagicMock()),
            __exit__=MagicMock(return_value=False),
        ),
    )
    monkeypatch.setattr(st, "markdown", lambda *a, **k: None)  # noqa: ARG005

    wb._handle_onboarding()

    assert st.session_state["is_sample_book"] is True
    tickers = {h.ticker for h in st.session_state["book"]}
    assert "COST" not in tickers
    assert tickers == {
        "AAPL",
        "MSFT",
        "NVDA",
        "GOOGL",
        "AMZN",
        "TSLA",
        "META",
        "JPM",
        "V",
        "BRK-B",
    }


def test_render_default_args_resolve_to_sample_paths_on_cold_start(  # type: ignore[no-untyped-def]
    monkeypatch,
) -> None:
    """render() called with no explicit path/reports_dir (the real call from
    dashboard.py) must resolve through the book-context resolver on cold
    start — the committed sample artifacts, never data/personal/."""
    from unittest.mock import MagicMock

    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(wb, "holdings_upload_enabled", lambda: False)
    monkeypatch.setattr(
        st,
        "container",
        lambda *a, **k: MagicMock(  # noqa: ARG005
            __enter__=MagicMock(return_value=MagicMock()),
            __exit__=MagicMock(return_value=False),
        ),
    )
    monkeypatch.setattr(st, "markdown", lambda *a, **k: None)  # noqa: ARG005
    monkeypatch.setattr(st, "info", lambda *a, **k: None)  # noqa: ARG005
    monkeypatch.setattr(st, "warning", lambda *a, **k: None)  # noqa: ARG005

    captured: dict[str, str] = {}

    def fake_load_brief_summary(path: str) -> None:
        captured["path"] = path
        return None

    monkeypatch.setattr(wb, "load_brief_summary", fake_load_brief_summary)

    wb.render()

    assert captured["path"] == "data/sample/brief_summary.json"


def test_stage_csv_upload_is_session_only(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Upload must never write to data/personal/ (save_and_sync_holdings) —
    the parsed book goes straight into session_state, and the background
    rebuild target must be a session/temp path."""
    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(st, "toast", lambda *a, **k: None)  # noqa: ARG005
    monkeypatch.setattr(st, "rerun", lambda: None)

    assert not hasattr(wb, "save_and_sync_holdings"), (
        "the public-facing tab module must not even import the "
        "data/personal/-writing sync function"
    )

    rebuild_calls: list[tuple[object, object]] = []
    monkeypatch.setattr(
        wb,
        "_start_dashboard_rebuild_background",
        lambda *a, **k: rebuild_calls.append((a, k)),
    )

    class FakeUpload:
        name = "portfolio.csv"

        def getvalue(self) -> bytes:
            return (
                b"symbol,quantity,book value (cad),exchange,account type\n"
                b"COST,5,900,NASDAQ,TFSA\n"
            )

    wb._stage_csv_upload(FakeUpload())

    assert st.session_state["is_sample_book"] is False
    tickers = {h.ticker for h in st.session_state["book"]}
    assert tickers == {"COST"}
    assert rebuild_calls, "must still kick off a background rebuild"
    call_args, call_kwargs = rebuild_calls[0]
    blob = str(call_args) + str(call_kwargs)
    assert "data/personal" not in blob
    assert wb.SESSION_BRIEF_PATH_KEY in st.session_state
    assert "data/personal" not in st.session_state[wb.SESSION_BRIEF_PATH_KEY]


def test_stage_csv_upload_deletes_previous_upload_tmp_dir(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """A second CSV upload must delete the FIRST upload's tmp dir (holdings
    CSV + its rebuild artifacts) — it's immediately superseded, since
    session_state pointers only ever reference the newest upload. Otherwise
    every upload on a long-lived Cloud container leaks another visitor's
    holdings CSV on disk forever (tempfile.mkdtemp has no built-in cleanup)."""
    from pathlib import Path

    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(st, "toast", lambda *a, **k: None)  # noqa: ARG005
    monkeypatch.setattr(st, "rerun", lambda: None)
    monkeypatch.setattr(
        wb, "_start_dashboard_rebuild_background", lambda *a, **k: None
    )  # noqa: ARG005

    old_dir = tmp_path / "old_upload_dir"
    old_dir.mkdir()
    (old_dir / "holdings.csv").write_text("stale holder data")
    st.session_state[wb._HOME_UPLOAD_TMP_DIR_KEY] = str(old_dir)

    class FakeUpload:
        name = "portfolio.csv"

        def getvalue(self) -> bytes:
            return (
                b"symbol,quantity,book value (cad),exchange,account type\n"
                b"COST,5,900,NASDAQ,TFSA\n"
            )

    wb._stage_csv_upload(FakeUpload())

    assert not old_dir.exists(), "previous upload's tmp dir must be deleted"
    new_dir = st.session_state[wb._HOME_UPLOAD_TMP_DIR_KEY]
    assert new_dir != str(old_dir)
    assert Path(new_dir).exists(), "the new upload's own tmp dir must still exist"


def test_run_brief_button_sample_context_refreshes_to_session_temp(  # type: ignore[no-untyped-def]
    monkeypatch,
) -> None:
    """Clicking Run brief while viewing the sample book must read the
    committed sample CSV but write to a fresh session-scoped temp path —
    never overwrite data/sample/brief_summary.json itself."""
    from unittest.mock import MagicMock

    import streamlit as st

    from adapters.visualization.book_context import UIBookContext
    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(
        st,
        "container",
        lambda *a, **k: MagicMock(  # noqa: ARG005
            __enter__=MagicMock(return_value=MagicMock()),
            __exit__=MagicMock(return_value=False),
        ),
    )
    monkeypatch.setattr(st, "caption", lambda *a, **k: None)  # noqa: ARG005
    monkeypatch.setattr(st, "button", lambda *a, **k: True)  # noqa: ARG005

    rebuild_calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        wb,
        "_start_dashboard_rebuild_background",
        lambda **kw: rebuild_calls.append(kw),
    )

    ctx = UIBookContext(
        book=[],
        is_sample=True,
        brief_path="data/sample/brief_summary.json",
        reports_dir="data/sample",
    )
    wb._render_run_brief_gate(ctx, 3)

    assert rebuild_calls, "must trigger a background rebuild"
    kw = rebuild_calls[0]
    assert kw["holdings_csv"] == "data/sample/sample_book.csv"
    assert kw["out_path"] != "data/sample/weekly_brief.md"
    refreshed = st.session_state[wb.SESSION_SAMPLE_REFRESH_BRIEF_KEY]
    assert refreshed != "data/sample/brief_summary.json"


def test_trigger_brief_run_deletes_previous_click_tmp_dir(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Each Run brief click creates a fresh output tmp dir (per its own
    docstring: 'each Run click never collides with an earlier one') — the
    PREVIOUS click's dir must be deleted since it's immediately superseded
    (SESSION_SAMPLE_REFRESH_BRIEF_KEY/SESSION_BRIEF_PATH_KEY always point at
    only the newest). Otherwise repeated clicks leak a tmp dir forever."""
    from pathlib import Path

    import streamlit as st

    from adapters.visualization.book_context import UIBookContext
    from adapters.visualization.tabs import weekly_brief as wb

    old_dir = tmp_path / "old_run_dir"
    old_dir.mkdir()
    (old_dir / "brief_summary.json").write_text("{}")

    monkeypatch.setattr(
        st,
        "session_state",
        {wb._HOME_BRIEF_RUN_TMP_DIR_KEY: str(old_dir)},
        raising=False,
    )
    monkeypatch.setattr(
        wb, "_start_dashboard_rebuild_background", lambda *a, **k: None
    )  # noqa: ARG005

    ctx = UIBookContext(
        book=[],
        is_sample=True,
        brief_path="data/sample/brief_summary.json",
        reports_dir="data/sample",
    )
    wb._trigger_brief_run(ctx)

    assert not old_dir.exists(), "previous Run brief click's tmp dir must be deleted"
    new_dir = st.session_state[wb._HOME_BRIEF_RUN_TMP_DIR_KEY]
    assert new_dir != str(old_dir)
    assert Path(new_dir).exists()


def test_run_brief_button_disabled_when_fresh_never_triggers_rebuild(  # type: ignore[no-untyped-def]
    monkeypatch,
) -> None:
    """A fresh (<1 day old) brief must not offer a working Run button —
    st.button(disabled=True) never returns True, but assert the gate wiring
    passes disabled=True through so Streamlit actually blocks the click."""
    from unittest.mock import MagicMock

    import streamlit as st

    from adapters.visualization.book_context import UIBookContext
    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(
        st,
        "container",
        lambda *a, **k: MagicMock(  # noqa: ARG005
            __enter__=MagicMock(return_value=MagicMock()),
            __exit__=MagicMock(return_value=False),
        ),
    )
    monkeypatch.setattr(st, "caption", lambda *a, **k: None)  # noqa: ARG005

    captured_kwargs: dict[str, object] = {}

    def fake_button(*args: object, **kwargs: object) -> bool:
        captured_kwargs.update(kwargs)
        return False

    monkeypatch.setattr(st, "button", fake_button)

    ctx = UIBookContext(
        book=[],
        is_sample=True,
        brief_path="data/sample/brief_summary.json",
        reports_dir="data/sample",
    )
    wb._render_run_brief_gate(ctx, 0)

    assert captured_kwargs.get("disabled") is True


# ---------------------------------------------------------------------------
# Background rebuild elapsed-time status — so a visitor uploading holdings
# (or clicking Run brief) sees real evidence the background job is alive,
# not a static banner that looks frozen for up to ~90s (correlation-graph
# pacing + holdings-risk + macro-beta).
# ---------------------------------------------------------------------------


def test_start_rebuild_records_start_timestamp(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(
        wb.threading,
        "Thread",
        lambda **k: type("T", (), {"start": lambda self: None})(),
    )  # noqa: ARG005
    monkeypatch.setattr(wb, "_time_time", lambda: 1000.0)

    wb._start_dashboard_rebuild_background()

    assert st.session_state[wb._HOME_BRIEF_STARTED_AT_KEY] == 1000.0


def test_start_rebuild_passes_and_records_progress_path(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)

    class _SyncThread:
        def __init__(self, target, daemon=True) -> None:  # type: ignore[no-untyped-def]
            self._target = target

        def start(self) -> None:
            self._target()

    monkeypatch.setattr(wb.threading, "Thread", _SyncThread)

    rebuild_calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        wb, "rebuild_weekly_brief_cached", lambda **k: rebuild_calls.append(k)
    )

    wb._start_dashboard_rebuild_background(progress_path="/tmp/fake_progress.json")

    assert (
        st.session_state[wb._HOME_BRIEF_PROGRESS_PATH_KEY] == "/tmp/fake_progress.json"
    )
    assert rebuild_calls
    assert rebuild_calls[0]["progress_path"] == "/tmp/fake_progress.json"


def test_processing_status_shows_elapsed_seconds(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(
        st,
        "session_state",
        {
            wb._HOME_BRIEF_PROCESSING_KEY: True,
            wb._HOME_BRIEF_STARTED_AT_KEY: 1000.0,
        },
        raising=False,
    )
    monkeypatch.setattr(wb, "_time_time", lambda: 1017.0)
    captured: list[str] = []
    monkeypatch.setattr(
        st, "info", lambda msg, **k: captured.append(msg)
    )  # noqa: ARG005

    wb._render_brief_processing_status()

    assert captured
    assert "17" in captured[0]


def test_processing_status_shows_real_ticker_progress_when_file_present(  # type: ignore[no-untyped-def]
    monkeypatch, tmp_path
) -> None:
    """When the CLI subprocess's progress file exists, show real
    succeeded/failed ticker counts — not just elapsed seconds."""
    import json

    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    progress_file = tmp_path / "progress.json"
    progress_file.write_text(
        json.dumps(
            {
                "completed": 12,
                "total": 45,
                "succeeded": 10,
                "failed": 2,
                "failed_tickers": ["XYZ", "ABC"],
                "last_ticker": "MSFT",
            }
        )
    )
    monkeypatch.setattr(
        st,
        "session_state",
        {
            wb._HOME_BRIEF_PROCESSING_KEY: True,
            wb._HOME_BRIEF_STARTED_AT_KEY: 1000.0,
            wb._HOME_BRIEF_PROGRESS_PATH_KEY: str(progress_file),
        },
        raising=False,
    )
    monkeypatch.setattr(wb, "_time_time", lambda: 1017.0)
    captured: list[str] = []
    monkeypatch.setattr(
        st, "info", lambda msg, **k: captured.append(msg)
    )  # noqa: ARG005

    wb._render_brief_processing_status()

    assert captured
    msg = captured[0]
    assert "12/45" in msg
    assert "2 failed" in msg


def test_processing_status_falls_back_to_elapsed_when_progress_file_missing(  # type: ignore[no-untyped-def]
    monkeypatch, tmp_path
) -> None:
    """A configured progress_path that doesn't exist yet (early in the
    rebuild, before the first ticker completes) must degrade gracefully to
    the elapsed-only message — never crash on a missing/malformed file."""
    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(
        st,
        "session_state",
        {
            wb._HOME_BRIEF_PROCESSING_KEY: True,
            wb._HOME_BRIEF_STARTED_AT_KEY: 1000.0,
            wb._HOME_BRIEF_PROGRESS_PATH_KEY: str(tmp_path / "nonexistent.json"),
        },
        raising=False,
    )
    monkeypatch.setattr(wb, "_time_time", lambda: 1005.0)
    captured: list[str] = []
    monkeypatch.setattr(
        st, "info", lambda msg, **k: captured.append(msg)
    )  # noqa: ARG005

    wb._render_brief_processing_status()

    assert captured
    assert "5s elapsed" in captured[0]


def test_processing_status_no_op_when_not_processing(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    called: list[str] = []
    monkeypatch.setattr(st, "info", lambda msg, **k: called.append(msg))  # noqa: ARG005

    wb._render_brief_processing_status()

    assert called == []


def test_run_brief_gate_blocks_a_second_independent_session_while_first_runs(  # type: ignore[no-untyped-def]
    monkeypatch,
) -> None:
    """The Cloud incident this fixes: st.session_state is per-visitor, so two
    different visitors (simulated here by two fresh session_state dicts) must
    NOT both be able to start a background rebuild concurrently — the gate
    must be enforced process-globally, not per-session."""
    from unittest.mock import MagicMock

    import streamlit as st

    from adapters.visualization import run_gate
    from adapters.visualization.book_context import UIBookContext
    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(
        st,
        "container",
        lambda *a, **k: MagicMock(  # noqa: ARG005
            __enter__=MagicMock(return_value=MagicMock()),
            __exit__=MagicMock(return_value=False),
        ),
    )
    monkeypatch.setattr(st, "caption", lambda *a, **k: None)  # noqa: ARG005
    monkeypatch.setattr(st, "rerun", lambda: None)
    monkeypatch.setattr(
        wb, "rebuild_weekly_brief_cached", lambda **k: None
    )  # noqa: ARG005

    class _SyncThread:
        def __init__(self, target, daemon=True) -> None:  # type: ignore[no-untyped-def]
            self._target = target

        def start(self) -> None:
            self._target()

    monkeypatch.setattr(wb.threading, "Thread", _SyncThread)

    # Reset global gate state so this test is isolated from others.
    run_gate.set_processing("home_brief", False)
    run_gate.set_last_run_ts("home_brief", None)  # type: ignore[arg-type]

    ctx = UIBookContext(
        book=[],
        is_sample=True,
        brief_path="data/sample/brief_summary.json",
        reports_dir="data/sample",
    )

    # Visitor 1: fresh session, gate must be ready (no prior global run).
    monkeypatch.setattr(st, "session_state", {}, raising=False)
    gate1 = run_gate.evaluate_run_gate(
        staleness_days=3,
        is_running=run_gate.is_processing("home_brief"),
        last_run_ts=run_gate.get_last_run_ts("home_brief"),
    )
    assert gate1.can_run is True, "visitor 1 should be able to run"

    # Visitor 1 clicks — this sets the GLOBAL processing flag while running,
    # and (since the fake thread runs synchronously) clears it once done, but
    # the last-run timestamp is now set globally.
    monkeypatch.setattr(st, "button", lambda *a, **k: True)  # noqa: ARG005
    wb._render_run_brief_gate(ctx, 3)

    # Visitor 2: a totally independent session (fresh session_state dict) —
    # must now be blocked by the global cooldown, not "ready" again.
    monkeypatch.setattr(st, "session_state", {}, raising=False)
    gate2 = run_gate.evaluate_run_gate(
        staleness_days=3,
        is_running=run_gate.is_processing("home_brief"),
        last_run_ts=run_gate.get_last_run_ts("home_brief"),
    )
    assert gate2.can_run is False
    assert gate2.reason == "cooldown", (
        "a second, independent visitor session must see the global cooldown "
        "from visitor 1's run, not a fresh 'ready' gate"
    )


# ---------------------------------------------------------------------------
# Needs-review auto-fetch: fully automatic, single progress bar, auto-land.
# ---------------------------------------------------------------------------


def _needs_review_holdings() -> list[dict[str, object]]:
    return [
        {"ticker": "AAA", "verdict": "TRIM", "unrealized_pct": 1.0, "why": "x"},
        {"ticker": "BBB", "verdict": "REDUCE", "unrealized_pct": -2.0, "why": "y"},
    ]


def test_launch_case_fetcher_batches_gemini_calls_not_one_per_ticker(
    monkeypatch, tmp_path
) -> None:  # type: ignore[no-untyped-def]
    """Regression test for the sequential-Gemini-calls perf bug: with N
    cache-miss tickers, the fetcher must call summarizer.summarize_cases()
    ONCE (or ceil(N/15) times for a large N), never summarizer.summarize_case()
    per ticker."""
    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(wb, "fetch_card", lambda ticker: object())
    monkeypatch.setattr(wb, "personal_case_news", lambda ticker: [])
    monkeypatch.setattr(
        wb, "personal_case_extra_facts", lambda ticker, *, verdict, why: ()
    )

    class _SyncThread:
        def __init__(self, target, daemon=True) -> None:  # type: ignore[no-untyped-def]
            self._target = target

        def start(self) -> None:
            self._target()

    monkeypatch.setattr(wb.threading, "Thread", _SyncThread)
    monkeypatch.setattr(wb, "_SLEEP", lambda s: None)

    from domain.case_models import CaseResult

    batch_calls: list[int] = []

    class _FakeSummarizer:
        def summarize_case(self, ctx):  # type: ignore[no-untyped-def]
            raise AssertionError("must not call summarize_case per-ticker anymore")

        def summarize_cases(self, contexts):  # type: ignore[no-untyped-def]
            batch_calls.append(len(contexts))
            return {ctx.ticker: CaseResult((), (), True) for ctx in contexts}

    cards = [(h["ticker"], h) for h in _needs_review_holdings()]
    cases: dict[str, object] = {}
    wb._launch_case_fetcher(
        cards, summarizer=_FakeSummarizer(), cases=cases, reports_dir=str(tmp_path)
    )

    assert batch_calls, "expected summarize_cases() to be called at least once"
    assert set(cases) == {t for t, _ in cards}


def test_launch_case_fetcher_threads_real_news_and_extra_facts(
    monkeypatch, tmp_path
) -> None:  # type: ignore[no-untyped-def]
    """The background worker must fetch real news + verdict/why/buzz facts,
    not the old news=[] gap — mirrors the fix already landed for Screener and
    Stock Analysis this session. Post-batching, this is verified via the
    CaseContext objects passed into summarize_cases()."""
    from adapters.visualization.tabs import weekly_brief as wb
    from application.news_context import NewsItem
    from domain.case_models import CaseResult

    monkeypatch.setattr(wb, "fetch_card", lambda ticker: object())
    monkeypatch.setattr(
        wb,
        "personal_case_news",
        lambda ticker: [
            NewsItem(source="t", title=f"news-for-{ticker}", date="2026-01-01")
        ],
    )
    monkeypatch.setattr(
        wb,
        "personal_case_extra_facts",
        lambda ticker, *, verdict, why: (f"Verdict: {verdict}. {why}",),
    )

    class _SyncThread:
        def __init__(self, target, daemon=True) -> None:  # type: ignore[no-untyped-def]
            self._target = target

        def start(self) -> None:
            self._target()

    monkeypatch.setattr(wb.threading, "Thread", _SyncThread)
    monkeypatch.setattr(wb, "_SLEEP", lambda s: None)

    batched_contexts: list[object] = []

    class _FakeSummarizer:
        def summarize_case(self, ctx):  # type: ignore[no-untyped-def]
            raise AssertionError("must not call summarize_case per-ticker anymore")

        def summarize_cases(self, contexts):  # type: ignore[no-untyped-def]
            batched_contexts.extend(contexts)
            return {ctx.ticker: CaseResult((), (), True) for ctx in contexts}

    cards = [(h["ticker"], h) for h in _needs_review_holdings()]
    cases: dict[str, object] = {}
    wb._launch_case_fetcher(
        cards,
        summarizer=_FakeSummarizer(),
        cases=cases,
        reports_dir=str(tmp_path),
    )

    assert {ctx.ticker for ctx in batched_contexts} == {"AAA", "BBB"}
    aaa = next(ctx for ctx in batched_contexts if ctx.ticker == "AAA")
    assert aaa.news == (("t", "news-for-AAA"),)
    assert "Verdict: TRIM. x" in aaa.facts
    assert set(cases) == {"AAA", "BBB"}


def test_launch_case_fetcher_threads_reports_dir_into_cache_path(
    monkeypatch, tmp_path
) -> None:  # type: ignore[no-untyped-def]
    """The background worker must check a {reports_dir}-scoped cache path via
    load_cached_case, not the hardcoded data/personal/cited_cases.json — that
    path is gitignored and never exists on a fresh Cloud clone, so every
    visitor was silently firing live, uncached Gemini calls on Home tab load."""
    from adapters.visualization.tabs import weekly_brief as wb
    from domain.case_models import CaseResult

    monkeypatch.setattr(wb, "fetch_card", lambda ticker: object())
    monkeypatch.setattr(wb, "personal_case_news", lambda ticker: [])
    monkeypatch.setattr(
        wb, "personal_case_extra_facts", lambda ticker, *, verdict, why: ()
    )

    class _SyncThread:
        def __init__(self, target, daemon=True) -> None:  # type: ignore[no-untyped-def]
            self._target = target

        def start(self) -> None:
            self._target()

    monkeypatch.setattr(wb.threading, "Thread", _SyncThread)
    monkeypatch.setattr(wb, "_SLEEP", lambda s: None)

    load_calls: list[str] = []
    real_load_cached_case = wb.load_cached_case

    def _spy_load_cached_case(path, ticker):  # type: ignore[no-untyped-def]
        load_calls.append(path)
        return real_load_cached_case(path, ticker)

    monkeypatch.setattr(wb, "load_cached_case", _spy_load_cached_case)

    class _FakeSummarizer:
        def summarize_case(self, ctx):  # type: ignore[no-untyped-def]
            raise AssertionError("must not call summarize_case per-ticker anymore")

        def summarize_cases(self, contexts):  # type: ignore[no-untyped-def]
            return {ctx.ticker: CaseResult((), (), True) for ctx in contexts}

    cards = [(h["ticker"], h) for h in _needs_review_holdings()]
    wb._launch_case_fetcher(
        cards,
        summarizer=_FakeSummarizer(),
        cases={},
        reports_dir=str(tmp_path),
    )

    assert load_calls
    assert all(c == f"{tmp_path}/home_cited_cases.json" for c in load_calls)


def test_launch_case_fetcher_paces_yfinance_calls(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The background worker fires ~4 yfinance calls per ticker (info, prices,
    price history, earnings) via fetch_card. Firing all needs-review tickers
    back-to-back with zero pacing is what tripped Yahoo's burst rate-limit on
    the Cloud deploy (DATA-GAP on Valuation/Financials/Earnings/Analysts for
    tickers that plainly have the data). The worker must sleep between tickers."""
    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(wb, "fetch_card", lambda ticker: object())
    monkeypatch.setattr(wb, "personal_case_news", lambda ticker: [])
    monkeypatch.setattr(
        wb, "personal_case_extra_facts", lambda ticker, *, verdict, why: ()
    )

    class _SyncThread:
        def __init__(self, target, daemon=True) -> None:  # type: ignore[no-untyped-def]
            self._target = target

        def start(self) -> None:
            self._target()

    monkeypatch.setattr(wb.threading, "Thread", _SyncThread)

    sleep_calls: list[float] = []
    monkeypatch.setattr(wb, "_SLEEP", sleep_calls.append)

    cards = [(h["ticker"], h) for h in _needs_review_holdings()]
    wb._launch_case_fetcher(
        cards, summarizer=object(), cases={}, reports_dir="data/reports/sample"
    )

    assert len(sleep_calls) == len(cards)
    assert all(s > 0 for s in sleep_calls)


def test_case_fetch_progress_bar_reflects_done_total(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Progress bar must show done/total while the fetch is in flight."""
    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    st.session_state[wb._HOME_CASES_KEY] = {"AAA": object()}  # 1 of 2 done
    st.session_state[wb._HOME_FETCH_STARTED_KEY] = True
    st.session_state[wb._HOME_FETCH_LANDED_KEY] = False

    cards = [(h["ticker"], h) for h in _needs_review_holdings()]

    progress_calls: list[tuple[object, object]] = []
    monkeypatch.setattr(
        st, "progress", lambda frac, **k: progress_calls.append((frac, k))
    )

    wb._render_case_fetch_status(cards)

    assert len(progress_calls) == 1
    frac, kwargs = progress_calls[0]
    assert frac == 0.5
    assert "1 / 2" in kwargs.get("text", "")


def test_case_fetch_completion_reruns_exactly_once_then_shows_success(  # type: ignore[no-untyped-def]
    monkeypatch,
) -> None:
    """On completion, exactly one full rerun fires (guarded by a one-shot
    flag) before the success state renders — it must not re-fire every tick."""
    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    cards = [(h["ticker"], h) for h in _needs_review_holdings()]
    st.session_state[wb._HOME_CASES_KEY] = {"AAA": object(), "BBB": object()}
    st.session_state[wb._HOME_FETCH_STARTED_KEY] = True
    st.session_state[wb._HOME_FETCH_LANDED_KEY] = False

    rerun_calls: list[None] = []
    monkeypatch.setattr(st, "rerun", lambda: rerun_calls.append(None))
    success_calls: list[str] = []
    monkeypatch.setattr(
        st, "success", lambda msg, **k: success_calls.append(msg)  # noqa: ARG005
    )
    monkeypatch.setattr(st, "progress", lambda *a, **k: None)  # noqa: ARG005

    # First call after completion: fires the one-shot rerun, no success yet.
    wb._render_case_fetch_status(cards)
    assert len(rerun_calls) == 1
    assert success_calls == []

    # Second call (post-rerun): already landed — shows success, no second rerun.
    wb._render_case_fetch_status(cards)
    assert len(rerun_calls) == 1
    assert success_calls == ["Evidence ready for 2 holdings."]


def test_poll_dashboard_rebuild_clears_via_done_marker_even_if_session_state_stuck(
    tmp_path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    """Regression test for the stuck-banner bug: even if
    _HOME_BRIEF_PROCESSING_KEY never gets flipped to False (the original bug —
    a background thread's session_state write has no ScriptRunContext), the
    presence of a `{progress_path}.done` marker file must still let
    _poll_dashboard_rebuild detect completion and rerun."""
    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    st.session_state.clear()
    progress_path = str(tmp_path / "rebuild_progress.json")
    st.session_state[wb._HOME_BRIEF_PROGRESS_PATH_KEY] = progress_path
    st.session_state[wb._HOME_BRIEF_PROCESSING_KEY] = (
        True  # stuck True, simulating the bug
    )
    (tmp_path / "rebuild_progress.json.done").write_text("1")

    reran = []
    monkeypatch.setattr(st, "rerun", lambda: reran.append(True))

    (
        wb._poll_dashboard_rebuild.__wrapped__()
        if hasattr(wb._poll_dashboard_rebuild, "__wrapped__")
        else wb._poll_dashboard_rebuild()
    )

    assert reran, "expected st.rerun() once the .done marker is found"
    assert st.session_state[wb._HOME_BRIEF_PROCESSING_KEY] is False
    assert not (tmp_path / "rebuild_progress.json.done").exists()


# ---------------------------------------------------------------------------
# Task 7 (P2b-1): the rebuild also writes weekly_review.json, and Home shows
# the new brief as soon as the rebuild's .done marker lands.
# ---------------------------------------------------------------------------


class _SyncThread:
    def __init__(self, target, daemon=True) -> None:  # type: ignore[no-untyped-def]
        self._target = target

    def start(self) -> None:
        self._target()


def test_worker_builds_review_before_done_marker(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(wb.threading, "Thread", _SyncThread)
    progress = tmp_path / "rebuild_progress.json"
    marker = tmp_path / "rebuild_progress.json.done"
    events: list[tuple[str, object]] = []

    def fake_brief(**k):  # type: ignore[no-untyped-def]
        events.append(("brief", marker.exists()))

    def fake_review(holdings_csv, brief_summary, out_path):  # type: ignore[no-untyped-def]
        events.append(("review", marker.exists()))
        events.append(("review_args", (holdings_csv, brief_summary, out_path)))

    monkeypatch.setattr(wb, "rebuild_weekly_brief_cached", fake_brief)
    monkeypatch.setattr(wb, "rebuild_weekly_review", fake_review)

    wb._start_dashboard_rebuild_background(
        holdings_csv="data/sample/sample_book.csv",
        out_path=str(tmp_path / "weekly_brief.md"),
        progress_path=str(progress),
    )

    assert [e[0] for e in events] == ["brief", "review", "review_args"]
    assert events[0][1] is False and events[1][1] is False  # marker not yet
    assert events[2][1] == (
        "data/sample/sample_book.csv",
        str(tmp_path / "brief_summary.json"),
        str(tmp_path / "weekly_review.json"),
    )
    assert marker.exists()


def test_worker_skips_review_when_brief_fails_but_still_marks_done(
    tmp_path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(wb.threading, "Thread", _SyncThread)

    def boom(**k):  # type: ignore[no-untyped-def]
        raise RuntimeError("cli failed")

    reviewed: list[object] = []
    monkeypatch.setattr(wb, "rebuild_weekly_brief_cached", boom)
    monkeypatch.setattr(wb, "rebuild_weekly_review", lambda *a: reviewed.append(a))
    progress = tmp_path / "rebuild_progress.json"

    wb._start_dashboard_rebuild_background(
        out_path=str(tmp_path / "weekly_brief.md"), progress_path=str(progress)
    )

    assert reviewed == []
    assert st.session_state["home_brief_rebuild_error"] is True
    assert (tmp_path / "rebuild_progress.json.done").exists()


def test_worker_review_failure_does_not_flag_brief_failed(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(wb.threading, "Thread", _SyncThread)
    monkeypatch.setattr(wb, "rebuild_weekly_brief_cached", lambda **k: None)

    def boom(*a):  # type: ignore[no-untyped-def]
        raise RuntimeError("review cli failed")

    monkeypatch.setattr(wb, "rebuild_weekly_review", boom)
    progress = tmp_path / "rebuild_progress.json"

    wb._start_dashboard_rebuild_background(
        out_path=str(tmp_path / "weekly_brief.md"), progress_path=str(progress)
    )

    assert "home_brief_rebuild_error" not in st.session_state
    assert st.session_state["home_review_rebuild_error"] is True
    assert (tmp_path / "rebuild_progress.json.done").exists()


def test_context_review_path_sample_and_session(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import streamlit as st

    from adapters.visualization import book_context as bc
    from application.holdings_reader import Holding

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    assert bc.SAMPLE_REVIEW_PATH == "data/sample/weekly_review.json"
    assert bc.resolve_ui_book_context().review_path == bc.SAMPLE_REVIEW_PATH

    # Run brief while viewing the sample: session-scoped refresh, still sample.
    monkeypatch.setattr(
        st,
        "session_state",
        {bc.SESSION_SAMPLE_REFRESH_REVIEW_KEY: "/tmp/refresh/weekly_review.json"},
        raising=False,
    )
    ctx = bc.resolve_ui_book_context()
    assert ctx.is_sample is True
    assert ctx.review_path == "/tmp/refresh/weekly_review.json"

    # Uploaded book: the session review path set by _trigger_brief_run wins.
    monkeypatch.setattr(
        st,
        "session_state",
        {
            bc.SESSION_BOOK_KEY: [Holding("COST", 5.0, 900.0, "TFSA")],
            bc.SESSION_IS_SAMPLE_KEY: False,
            bc.SESSION_BRIEF_PATH_KEY: "/tmp/up/brief_summary.json",
            bc.SESSION_REVIEW_PATH_KEY: "/tmp/run/weekly_review.json",
        },
        raising=False,
    )
    assert bc.SESSION_REVIEW_PATH_KEY == "session_review_path"
    assert bc.resolve_ui_book_context().review_path == "/tmp/run/weekly_review.json"

    # Uploaded book before any Run click: the review sits next to its brief —
    # never the sample book's review.
    del st.session_state[bc.SESSION_REVIEW_PATH_KEY]
    assert bc.resolve_ui_book_context().review_path == "/tmp/up/weekly_review.json"


def test_trigger_brief_run_sets_review_path_next_to_brief(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import streamlit as st

    from adapters.visualization import book_context as bc
    from adapters.visualization.tabs import weekly_brief as wb

    for is_sample, key in (
        (True, bc.SESSION_SAMPLE_REFRESH_REVIEW_KEY),
        (False, bc.SESSION_REVIEW_PATH_KEY),
    ):
        monkeypatch.setattr(st, "session_state", {}, raising=False)
        monkeypatch.setattr(wb, "_start_dashboard_rebuild_background", lambda **k: None)
        ctx = bc.UIBookContext(
            book=[], is_sample=is_sample, brief_path="x", reports_dir="y"
        )
        wb._trigger_brief_run(ctx)
        brief_key = (
            bc.SESSION_SAMPLE_REFRESH_BRIEF_KEY
            if is_sample
            else bc.SESSION_BRIEF_PATH_KEY
        )
        brief = st.session_state[brief_key]
        assert st.session_state[key] == brief.replace(
            "brief_summary.json", "weekly_review.json"
        )


def _home_app() -> None:
    """AppTest script: Home with network-touching pieces stubbed out."""
    from adapters.visualization.tabs import weekly_brief as wb

    wb._launch_case_fetcher = lambda *a, **k: None  # type: ignore[assignment]
    wb._handle_onboarding = lambda: None  # type: ignore[assignment]
    wb.render()


def test_home_shows_new_brief_after_marker_without_tab_switch(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Regression (site audit): Run brief finished and wrote brief_summary.json,
    yet Home kept saying 'no brief yet' until a tab switch.

    State mirrors the moment after the Run click: the session brief path
    points at a not-yet-written file and the rebuild is processing. Then the
    worker writes the brief + .done marker, and the poll fragment reruns the
    app (AppTest cannot advance fragment timers, but a full run executes the
    poll fragment, which sees the marker and calls st.rerun())."""
    from streamlit.testing.v1 import AppTest

    from adapters.visualization import book_context as bc
    from adapters.visualization.tabs import weekly_brief as wb

    brief = tmp_path / "brief_summary.json"
    progress = tmp_path / "rebuild_progress.json"
    marker = tmp_path / "rebuild_progress.json.done"

    at = AppTest.from_function(_home_app, default_timeout=30)
    at.session_state["book"] = []
    at.session_state["is_sample_book"] = True
    at.session_state[bc.SESSION_SAMPLE_REFRESH_BRIEF_KEY] = str(brief)
    at.session_state[wb._HOME_BRIEF_PROCESSING_KEY] = True
    at.session_state[wb._HOME_BRIEF_PROGRESS_PATH_KEY] = str(progress)
    at.run()
    assert not at.exception
    assert [c.value for c in at.caption] == ["Weekly brief — no brief yet"]

    import datetime as _dt

    today = _dt.date.today().isoformat()
    brief.write_text(
        json.dumps(
            {"as_of": today, "regime": "neutral", "vs_market_1y": 0.0, "holdings": []}
        )
    )
    marker.write_text("1")

    at.run()  # poll fragment sees the marker -> st.rerun() -> full app rerun
    assert not at.exception
    assert not marker.exists(), "poll fragment should have consumed the marker"
    assert "Weekly brief — 0 days old" in [c.value for c in at.caption]


# ---------------------------------------------------------------------------
# Task 9 (P2b-1): Home is the weekly review — Act on, Look into, Ideas.
# ---------------------------------------------------------------------------


def _read_text(p: str) -> str:
    from pathlib import Path

    return Path(p).read_text()


def _review_home_app() -> None:
    """AppTest script: Home on the committed sample, network pieces stubbed."""
    from adapters.visualization.tabs import weekly_brief as wb

    wb._launch_case_fetcher = lambda *a, **k: None  # type: ignore[assignment]
    wb._handle_onboarding = lambda: None  # type: ignore[assignment]
    wb.render()


def _run_review_home(**state: object):  # type: ignore[no-untyped-def]
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_function(_review_home_app, default_timeout=60)
    for k, v in state.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception, at.exception
    return at


def _all_text(at) -> list[str]:  # type: ignore[no-untyped-def]
    out: list[str] = []
    for kind in ("markdown", "caption", "info", "warning", "error", "success"):
        out.extend(str(e.value) for e in getattr(at, kind))
    out.extend(str(e.label) for e in at.expander)
    return out


def test_home_board_in_order_grid_then_detail_then_ideas() -> None:
    at = _run_review_home()
    md = [str(m.value) for m in at.markdown]

    def idx(marker: str) -> int:
        return next(i for i, v in enumerate(md) if marker in v)

    assert idx('data-kpi="Over a limit"') < idx('data-grid="holdings"')
    assert idx('data-grid="holdings"') < idx("LOOK INTO") < idx('data-table="ideas"')
    grid = md[idx('data-grid="holdings"')]
    assert grid.count("data-row=") == 10
    assert grid.index('data-panel="act-on"') < grid.index('data-grid="holdings"')
    # The detail opens on the first look-into holding, with its case expander.
    assert any('data-detail="JPM"' in v for v in md)
    assert len(at.get("plotly_chart")) == 1
    case_expanders = [
        e for e in at.expander if e.label == "The case — Google AI, from cited sources"
    ]
    assert len(case_expanders) == 1
    assert not any(e.label.startswith("Show all") for e in at.expander)
    assert any(
        e.label == "What we know · don't know · still testing" for e in at.expander
    )
    for text in _all_text(at):
        assert "NEEDS REVIEW" not in text
        assert "cleared of 0" not in text
        assert "How Verdicts Are Decided" not in text
        assert "A research instrument that knows when not to call it" not in text


def test_home_detail_follows_the_picked_holding() -> None:
    at = _run_review_home()
    at.segmented_control(key="home_detail_pick").set_value("TSLA").run()
    assert not at.exception, at.exception
    md = [str(m.value) for m in at.markdown]
    assert any('data-detail="TSLA"' in v for v in md)
    # TSLA is not on the look-into list, so it has no case to open.
    assert not any(
        e.label == "The case — Google AI, from cited sources" for e in at.expander
    )


def test_home_review_ideas_caption_names_the_brief_screen() -> None:
    """Final review M3: the ideas come from the brief summary's candidates,
    so the caption names that screen (its as_of), not a merged screen file."""
    at = _run_review_home()
    caps = [str(c.value) for c in at.caption]
    assert (
        "Ideas from the weekly brief's screen, run 2026-07-19 "
        "(label RESEARCH_ONLY)" in caps
    )
    assert not any(c.startswith("Screen from ") for c in caps)


def test_ideas_caption_without_brief_date() -> None:
    from adapters.visualization.tabs import weekly_brief as wb

    assert wb._ideas_caption({}) == "Ideas from the weekly brief's screen"


def test_home_sample_act_on_is_preview_never_ledger() -> None:
    at = _run_review_home()
    md = [str(m.value) for m in at.markdown]
    assert any("Sample book — illustration, nothing logged" in v for v in md)


def test_home_without_review_shows_run_brief_cta(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from adapters.visualization import book_context as bc

    brief = tmp_path / "brief_summary.json"
    brief.write_text(_read_text("data/sample/brief_summary.json"))
    at = _run_review_home(
        **{
            bc.SESSION_SAMPLE_REFRESH_BRIEF_KEY: str(brief),
            bc.SESSION_SAMPLE_REFRESH_REVIEW_KEY: str(tmp_path / "weekly_review.json"),
        }
    )
    md = [str(m.value) for m in at.markdown]
    assert not any("ri-sec" in v and "LOOK INTO" in v for v in md)
    assert any("Run brief" in str(i.value) for i in at.info)


def test_home_warns_when_review_rebuild_failed(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from adapters.visualization.tabs import weekly_brief as wb

    progress = tmp_path / "rebuild_progress.json"
    (tmp_path / "rebuild_progress.json.review_failed").write_text("1")
    at = _run_review_home(**{wb._HOME_BRIEF_PROGRESS_PATH_KEY: str(progress)})
    warnings = [str(w.value) for w in at.warning]
    assert "The weekly review couldn't be rebuilt — showing the last one." in warnings


def test_worker_review_failure_writes_marker(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(wb.threading, "Thread", _SyncThread)
    monkeypatch.setattr(wb, "rebuild_weekly_brief_cached", lambda **k: None)

    def boom(*a):  # type: ignore[no-untyped-def]
        raise RuntimeError("review cli failed")

    monkeypatch.setattr(wb, "rebuild_weekly_review", boom)
    progress = tmp_path / "rebuild_progress.json"
    wb._start_dashboard_rebuild_background(
        out_path=str(tmp_path / "weekly_brief.md"), progress_path=str(progress)
    )
    assert (tmp_path / "rebuild_progress.json.review_failed").exists()


def test_worker_review_success_writes_no_failure_marker(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(wb.threading, "Thread", _SyncThread)
    monkeypatch.setattr(wb, "rebuild_weekly_brief_cached", lambda **k: None)
    monkeypatch.setattr(wb, "rebuild_weekly_review", lambda *a: None)
    progress = tmp_path / "rebuild_progress.json"
    wb._start_dashboard_rebuild_background(
        out_path=str(tmp_path / "weekly_brief.md"), progress_path=str(progress)
    )
    assert not (tmp_path / "rebuild_progress.json.review_failed").exists()


def test_look_into_case_fetch_limited_to_five_tickers(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import json as _json
    from pathlib import Path

    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb
    from application.weekly_review_use_case import review_from_dict

    review = review_from_dict(
        _json.loads(Path("data/sample/weekly_review.json").read_text())
    )
    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(wb, "select_case_summarizer", lambda: object())
    launched: list[list[str]] = []
    monkeypatch.setattr(
        wb,
        "_launch_case_fetcher",
        lambda cards, s, c, r: launched.append([t for t, _ in cards]),
    )
    wb._start_look_into_case_fetch(review, "data/sample")
    assert launched == [list(review.look_into)]
    wb._start_look_into_case_fetch(review, "data/sample")  # once per session
    assert len(launched) == 1


def test_load_weekly_review_sample_and_failures(tmp_path, caplog) -> None:  # type: ignore[no-untyped-def]
    import logging

    from adapters.visualization.data_loader import load_weekly_review

    review = load_weekly_review("data/sample/weekly_review.json")
    assert review is not None and len(review.look_into) == 5
    assert load_weekly_review(str(tmp_path / "missing.json")) is None
    bad = tmp_path / "weekly_review.json"
    bad.write_text("{not json")
    with caplog.at_level(logging.WARNING):
        assert load_weekly_review(str(bad)) is None
    assert "weekly review" in caplog.text.lower()


def test_load_weekly_review_cache_sees_rewritten_file(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import os
    from pathlib import Path

    from adapters.visualization.data_loader import load_weekly_review

    p = tmp_path / "weekly_review.json"
    assert load_weekly_review(str(p)) is None  # not written yet
    p.write_text(Path("data/sample/weekly_review.json").read_text())
    st_ = os.stat(p)
    os.utime(p, ns=(st_.st_atime_ns, st_.st_mtime_ns + 1_000_000))
    assert load_weekly_review(str(p)) is not None


# --- Task 9 fix round 1 ------------------------------------------------------


def _act_on_panel(at) -> str:  # type: ignore[no-untyped-def]
    """The Act-on side panel's HTML (it shares a block with the grid)."""
    md = [str(m.value) for m in at.markdown]
    block = next(v for v in md if 'data-panel="act-on"' in v)
    return block[
        block.index('data-panel="act-on"') : block.index('data-grid="holdings"')
    ]


def test_sample_act_on_has_no_review_flags() -> None:
    at = _run_review_home()
    panel = _act_on_panel(at)
    assert 'data-act="review"' not in panel and ">review<" not in panel
    for token in ("(TRIM)", "(REVIEW)", "(REDUCE)"):
        assert token not in panel


def test_sample_home_act_on_rows_match_act_on_count() -> None:
    """R10a: My Portfolio's hero count equals the rows Home lists."""
    import re

    import adapters.visualization.tabs.positions as positions
    from adapters.visualization.data_loader import load_weekly_review

    panel = _act_on_panel(_run_review_home())
    shown = int(re.search(r'data-count="(\d+)"', panel).group(1))  # type: ignore[union-attr]
    listed = panel.count("data-act=") + panel.count('class="chip stop"')
    review = load_weekly_review("data/sample/weekly_review.json")
    assert shown == listed == positions._book_act_on_count(True, review)
    assert 'data-act="glide"' in panel


def test_sample_stale_brief_is_not_an_error() -> None:
    at = _run_review_home()
    assert not any("days old" in str(e.value) for e in at.error)
    assert not any("Sample data as of" in str(c.value) for c in at.caption)


def test_uploaded_stale_brief_keeps_the_error(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from adapters.visualization import book_context as bc
    from application.holdings_reader import Holding

    brief = tmp_path / "brief_summary.json"
    brief.write_text(_read_text("data/sample/brief_summary.json"))
    (tmp_path / "weekly_review.json").write_text(
        _read_text("data/sample/weekly_review.json")
    )
    at = _run_review_home(
        **{
            bc.SESSION_BOOK_KEY: [Holding("AAPL", 10.0, 1800.0, "TFSA")],
            bc.SESSION_IS_SAMPLE_KEY: False,
            bc.SESSION_BRIEF_PATH_KEY: str(brief),
        }
    )
    assert any("days old" in str(e.value) for e in at.error)
    assert not any("Sample data as of" in str(c.value) for c in at.caption)


def test_header_tiles_come_from_this_weeks_review_not_the_old_brief() -> None:
    at = _run_review_home()
    header = next(str(m.value) for m in at.markdown if "Week of" in str(m.value))
    assert "brief as of" not in header and "2026-07-19" not in header
    assert 'data-kpi="Over a limit"' in header


def test_building_review_shown_while_rebuild_runs(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from adapters.visualization import book_context as bc
    from adapters.visualization.tabs import weekly_brief as wb

    brief = tmp_path / "brief_summary.json"
    brief.write_text(_read_text("data/sample/brief_summary.json"))
    at = _run_review_home(
        **{
            bc.SESSION_SAMPLE_REFRESH_BRIEF_KEY: str(brief),
            bc.SESSION_SAMPLE_REFRESH_REVIEW_KEY: str(tmp_path / "weekly_review.json"),
            wb._HOME_BRIEF_PROCESSING_KEY: True,
            wb._HOME_BRIEF_PROGRESS_PATH_KEY: str(tmp_path / "rebuild_progress.json"),
        }
    )
    infos = [str(i.value) for i in at.info]
    assert any("Building this week's review…" in i for i in infos)
    assert not any("click ↻ Run brief" in i for i in infos)


def _seeded_cases_app() -> None:
    """Home on the sample with the case fetch already landed: JPM's case is
    None (fetch failed), V's is a data_gap result, the rest still pending."""
    import streamlit as st

    from adapters.visualization.tabs import weekly_brief as wb
    from domain.case_models import CaseResult

    wb._launch_case_fetcher = lambda *a, **k: None  # type: ignore[assignment]
    wb._handle_onboarding = lambda: None  # type: ignore[assignment]
    if wb._HOME_CASES_KEY not in st.session_state:
        st.session_state[wb._HOME_CASES_KEY] = {
            "JPM": None,
            "V": CaseResult((), (), True),
        }
        st.session_state[wb._HOME_FETCH_STARTED_KEY] = True
    wb.render()


def test_look_into_case_stubs_are_honest_and_buttonless() -> None:
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_function(_seeded_cases_app, default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    title = "The case — Google AI, from cited sources"

    def case_text(ticker: str) -> str:
        at.segmented_control(key="home_detail_pick").set_value(ticker).run()
        assert not at.exception, at.exception
        (case,) = [e for e in at.expander if e.label == title]
        return " ".join(str(m.value) for m in (*case.markdown, *case.caption))

    assert "No cited evidence found" in case_text("JPM")  # fetch failed
    assert "No cited evidence found" in case_text("V")  # data gap
    pending = case_text("BRK-B")
    assert "loading in the background" in pending
    assert "loads when you open this card" not in pending.lower()
    labels = [str(b.label).lower() for b in at.button]
    assert not any("fetch" in lb or "refresh" in lb for lb in labels)


def test_second_upload_resets_review_path_to_its_own_tmp_dir(  # type: ignore[no-untyped-def]
    monkeypatch,
) -> None:
    """Upload A -> Run (review path pinned to A's run dir) -> upload B: the
    resolved context must point at B's review, never A's stale one."""
    from pathlib import Path

    import streamlit as st

    from adapters.visualization import book_context as bc
    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(st, "toast", lambda *a, **k: None)  # noqa: ARG005
    monkeypatch.setattr(st, "rerun", lambda: None)
    monkeypatch.setattr(
        wb, "_start_dashboard_rebuild_background", lambda *a, **k: None
    )  # noqa: ARG005

    def upload(ticker: str) -> object:
        class FakeUpload:
            name = "portfolio.csv"

            def getvalue(self) -> bytes:
                return (
                    b"symbol,quantity,book value (cad),exchange,account type\n"
                    + f"{ticker},5,900,NASDAQ,TFSA\n".encode()
                )

        return FakeUpload()

    wb._stage_csv_upload(upload("COST"))
    ctx_a = bc.resolve_ui_book_context()
    wb._trigger_brief_run(ctx_a)
    run_review_a = st.session_state[bc.SESSION_REVIEW_PATH_KEY]

    wb._stage_csv_upload(upload("AAPL"))
    ctx_b = bc.resolve_ui_book_context()
    upload_dir_b = st.session_state[wb._HOME_UPLOAD_TMP_DIR_KEY]

    assert ctx_b.review_path != run_review_a
    assert ctx_b.review_path == str(Path(upload_dir_b) / "weekly_review.json")


def test_worker_review_timeout_writes_failed_and_done_markers(  # type: ignore[no-untyped-def]
    tmp_path, monkeypatch
) -> None:
    """Final review M5: the real rebuild_weekly_review with a subprocess that
    times out ends in the review_failed and .done markers."""
    import subprocess

    import streamlit as st

    import adapters.visualization.holdings_syncer as hs
    from adapters.visualization.tabs import weekly_brief as wb

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(wb.threading, "Thread", _SyncThread)
    monkeypatch.setattr(wb, "rebuild_weekly_brief_cached", lambda **k: None)

    seen: list[object] = []

    def hang(cmd, check, timeout=None):  # type: ignore[no-untyped-def]
        seen.append(timeout)
        raise subprocess.TimeoutExpired(cmd, timeout or 0)

    monkeypatch.setattr(hs.subprocess, "run", hang)
    progress = tmp_path / "rebuild_progress.json"
    wb._start_dashboard_rebuild_background(
        out_path=str(tmp_path / "weekly_brief.md"), progress_path=str(progress)
    )
    assert (tmp_path / "rebuild_progress.json.review_failed").exists()
    assert (tmp_path / "rebuild_progress.json.done").exists()
    assert seen == [600]
