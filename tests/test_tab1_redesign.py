"""Tests for Tab 1 Phase 5.4 redesign — Tasks 13-20."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from adapters.visualization.components.compact_card import (
    _hold_duration_text,
    _sub_score_bars_html,
    render_compact_card_html,
)
from domain.conviction import ActionType, ConvictionScore, OpportunityCard

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_card(
    ticker: str,
    conviction: float,
    action: ActionType = ActionType.BUY,
    sub_scores: dict[str, float] | None = None,
) -> OpportunityCard:
    now = datetime(2026, 6, 4, 10, 0, 0)
    # sub_scores are on a 0-10 scale (matching ConvictionScore domain model)
    score = ConvictionScore(
        ticker=ticker,
        score=conviction,
        sub_scores=sub_scores or {"sentiment": 8.0, "technical": 6.0},
        signals_firing=3,
        freshest_signal=now,
        explanation="Test explanation",
    )
    return OpportunityCard(
        ticker=ticker,
        conviction=conviction,
        action=action,
        alert_summary=f"{ticker} is showing strong signals",
        evidence=["RSI oversold", "Positive sentiment surge"],
        suggestion="Consider entering at market open",
        risks=["Earnings risk", "Sector rotation"],
        generated_at=now,
        conviction_score=score,
    )


# ---------------------------------------------------------------------------
# Task 17: compact_card enhancements
# ---------------------------------------------------------------------------


class TestHoldDurationText:
    # sub_scores are on 0-10 scale (domain model ConvictionScore)
    def test_high_scores_returns_hold_until_flip(self) -> None:
        result = _hold_duration_text({"sentiment": 9.0, "technical": 8.5})
        assert result == "Hold until flip"

    def test_medium_scores_position_hold(self) -> None:
        result = _hold_duration_text({"sentiment": 6.0, "technical": 5.0})
        assert result == "Position hold (5-10d)"

    def test_low_scores_monitor_daily(self) -> None:
        result = _hold_duration_text({"sentiment": 1.0, "technical": 2.0})
        assert result == "Monitor daily"

    def test_empty_sub_scores_returns_monitor_daily(self) -> None:
        result = _hold_duration_text({})
        assert result == "Monitor daily"


class TestSubScoreBarsHtml:
    # sub_scores are on 0-10 scale (domain model ConvictionScore)
    def test_returns_string(self) -> None:
        html = _sub_score_bars_html({"sentiment": 8.0, "technical": 6.0})
        assert isinstance(html, str)
        assert len(html) > 0

    def test_contains_score_labels(self) -> None:
        html = _sub_score_bars_html({"sentiment": 8.0})
        assert "Sentiment" in html

    def test_empty_returns_empty_string(self) -> None:
        html = _sub_score_bars_html({})
        assert html == ""

    def test_clamps_pct_to_100(self) -> None:
        # Value > 10 should clamp bar to 100%
        html = _sub_score_bars_html({"sentiment": 15.0})
        assert "100.0%" in html


class TestEnhancedCompactCard:
    def test_hold_duration_in_html(self) -> None:
        # sub_scores on 0-10 scale
        card = _make_card("AAPL", 8.5, sub_scores={"sentiment": 9.0, "technical": 8.5})
        html = render_compact_card_html(card, datetime(2026, 6, 4, 10, 30, 0))
        assert (
            "Hold until flip" in html
            or "Position hold" in html
            or "Short hold" in html
            or "Monitor" in html
        )

    def test_sub_score_bars_rendered(self) -> None:
        # sub_scores on 0-10 scale
        card = _make_card("NVDA", 7.5, sub_scores={"sentiment": 8.0, "technical": 7.0})
        html = render_compact_card_html(card, datetime(2026, 6, 4, 10, 30, 0))
        assert "Sentiment" in html

    def test_analyze_link_present(self) -> None:
        card = _make_card("TSLA", 7.0)
        html = render_compact_card_html(card, datetime(2026, 6, 4, 10, 30, 0))
        assert "Analyze TSLA" in html

    def test_ticker_still_present(self) -> None:
        card = _make_card("MSFT", 6.0)
        html = render_compact_card_html(card, datetime(2026, 6, 4, 10, 30, 0))
        assert "MSFT" in html

    def test_conviction_bar_still_present(self) -> None:
        card = _make_card("GOOG", 5.5)
        html = render_compact_card_html(card, datetime(2026, 6, 4, 10, 30, 0))
        assert "conviction-fill" in html

    def test_action_badge_still_present(self) -> None:
        card = _make_card("AMZN", 8.0, ActionType.BUY)
        html = render_compact_card_html(card, datetime(2026, 6, 4, 10, 30, 0))
        assert "BUY" in html

    def test_risks_still_present(self) -> None:
        card = _make_card("META", 7.2)
        html = render_compact_card_html(card, datetime(2026, 6, 4, 10, 30, 0))
        assert "Earnings risk" in html


# ---------------------------------------------------------------------------
# Task 20: Importability + data loader checks
# ---------------------------------------------------------------------------


def test_research_candidates_importable() -> None:
    from adapters.visualization.tabs.research_candidates import render

    assert callable(render)


def test_compact_card_importable() -> None:
    from adapters.visualization.components.compact_card import render_compact_card_html

    assert callable(render_compact_card_html)


def test_load_recommendations_latest_returns_sorted_list(tmp_path: Path) -> None:
    """load_recommendations_latest returns recs sorted by composite_score desc.

    Uses an isolated tmp DB, not the real committed data/recommendations.db —
    SQLiteStore's constructor always runs the full schema script on connect,
    which mutates that tracked file on every test run (bytes-on-disk change
    even with no data written), tripping the pre-push hook's "hook modified
    files" check for every contributor on every push.
    """
    from adapters.data.sqlite_store import SQLiteStore
    from adapters.visualization.data_loader import load_recommendations_latest
    from domain.models import (
        MultiHorizonPrediction,
        RecommendationGrade,
        StockRecommendation,
    )

    db_path = str(tmp_path / "recommendations.db")
    store = SQLiteStore(db_path)
    prediction = MultiHorizonPrediction(
        predicted_return_2d=0.01,
        predicted_return_5d=0.03,
        predicted_return_10d=0.05,
        confidence_2d=0.7,
        confidence_5d=0.8,
        confidence_10d=0.75,
    )
    for symbol, score in [("NVDA", 0.85), ("AAPL", 0.6), ("MSFT", 0.72)]:
        store.save_recommendation(
            StockRecommendation(
                symbol=symbol,
                week_start="2026-06-01",
                grade=RecommendationGrade.STRONG_BUY,
                composite_score=score,
                prediction=prediction,
                horizon_signals={"2d": "bullish", "5d": "bullish", "10d": "bullish"},
                reasoning="test",
                sources=["yfinance"],
                sentiment_score=0.6,
                divergence_score=0.3,
                divergence_type="bullish_divergence",
                technical_signal=0.5,
                rsi_14=45.0,
                macd=0.5,
            )
        )

    recs = load_recommendations_latest(db_path)
    assert len(recs) == 3
    scores = [r.composite_score for r in recs]
    assert scores == sorted(scores, reverse=True)


def test_load_recommendations_latest_missing_db_returns_empty() -> None:
    from adapters.visualization.data_loader import load_recommendations_latest

    recs = load_recommendations_latest("data/nonexistent_db_phase54.db")
    assert recs == []


def test_batch_fetch_prices_importable() -> None:
    from adapters.visualization.price_cache import batch_fetch_prices

    assert callable(batch_fetch_prices)


def test_fetch_index_prices_importable() -> None:
    from adapters.visualization.price_cache import fetch_index_prices

    assert callable(fetch_index_prices)


def test_research_candidates_render_no_raise(tmp_path: object) -> None:
    """research_candidates.render() handles missing reports dir without raising."""
    from adapters.visualization.tabs import research_candidates

    research_candidates.render(reports_dir=str(tmp_path))


# ---------------------------------------------------------------------------
# P2b-1 Task 10: screener source caption
# ---------------------------------------------------------------------------


def test_screen_source_caption_shows_date_and_dir() -> None:
    from adapters.visualization.tabs.research_candidates import (
        build_screen_source_caption,
    )

    cap = build_screen_source_caption("2026-12-10", "data/reports", 3)
    assert cap == "Screen from 2026-12-10 · data/reports"


def test_screen_source_caption_stale_hint_after_8_days() -> None:
    from adapters.visualization.tabs.research_candidates import (
        build_screen_source_caption,
    )

    fresh = build_screen_source_caption("2026-12-05", "data/reports", 8)
    stale = build_screen_source_caption("2026-12-04", "data/reports", 9)
    assert "sync-screens" not in fresh
    assert "Screen from 2026-12-04 · data/reports" in stale
    assert (
        "Newer screens are committed to main by the daily bot — "
        "run scripts/sync-screens.sh." in stale
    )
    assert "sync-screens" not in build_screen_source_caption("?", "d", None)


def _write_screen(d: Path, as_of: str) -> None:
    import json

    d.mkdir(parents=True, exist_ok=True)
    (d / f"screen_{as_of}.json").write_text(
        json.dumps({"as_of": as_of, "candidates": [], "universe_size": 1})
    )


def test_pick_us_screen_dir_prefers_newer_synced_screen(tmp_path: Path) -> None:
    from adapters.visualization.tabs.research_candidates import pick_us_screen_dir

    sample, synced = tmp_path / "sample", tmp_path / "reports"
    _write_screen(sample, "2026-12-01")
    _write_screen(synced, "2026-12-12")
    assert pick_us_screen_dir(str(sample), str(synced)) == str(synced)


def test_pick_us_screen_dir_keeps_primary_when_newer_or_tied(tmp_path: Path) -> None:
    from adapters.visualization.tabs.research_candidates import pick_us_screen_dir

    sample, synced = tmp_path / "sample", tmp_path / "reports"
    _write_screen(sample, "2026-12-12")
    _write_screen(synced, "2026-12-12")
    assert pick_us_screen_dir(str(sample), str(synced)) == str(sample)
    _write_screen(sample, "2026-12-13")
    assert pick_us_screen_dir(str(sample), str(synced)) == str(sample)
    assert pick_us_screen_dir(str(sample), str(tmp_path / "missing")) == str(sample)


_FIXTURES = Path(__file__).parent / "fixtures" / "screener"


class _OfflineTicker:
    """yfinance stand-in that fails fast, as if Yahoo were unreachable."""

    def __init__(self, *_a: object, **_k: object) -> None:
        pass

    def __getattr__(self, name: str) -> object:
        raise ConnectionError("offline test: no network")


def _go_offline(monkeypatch: object) -> None:
    """Rendering the Screener must not reach Yahoo (tests never hit the
    network); fail fast instead of retrying."""
    import yfinance as yf

    from adapters.visualization import price_cache

    monkeypatch.setattr(yf, "Ticker", _OfflineTicker)  # type: ignore[attr-defined]
    monkeypatch.setattr(price_cache, "_SLEEP", lambda _s: None)  # type: ignore[attr-defined]


def test_synced_screen_wins_but_cited_cases_still_load_from_context_dir(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Final review T10b: when the synced data/reports screen is newer, only
    the screen JSON comes from there; cited cases (never synced) still load
    from the context dir instead of silently vanishing."""
    import json
    import shutil

    from streamlit.testing.v1 import AppTest

    from adapters.visualization.tabs import research_candidates as rc

    ctx, synced = tmp_path / "ctx", tmp_path / "synced"
    ctx.mkdir()
    synced.mkdir()
    # A frozen screen + its matching cited cases: the daily bot rewrites
    # data/sample's copies (and prunes old snapshots), so the test can't use them.
    shutil.copy(_FIXTURES / "screen_2026-07-17.json", ctx)
    shutil.copy(_FIXTURES / "screen_cited_cases.json", ctx)
    newer = json.loads((_FIXTURES / "screen_2026-07-17.json").read_text())
    newer["as_of"] = "2026-07-20"
    (synced / "screen_2026-07-20.json").write_text(json.dumps(newer))
    monkeypatch.setattr(rc, "SYNCED_SCREENS_DIR", str(synced))  # type: ignore[attr-defined]
    _go_offline(monkeypatch)
    # Keep the repo's own Canada snapshots out: the merged screen takes the
    # newest date across both, so a fresh bot snapshot changed the caption.
    monkeypatch.setattr(rc, "CA_SCREENS_DIR", str(tmp_path / "no_ca"))  # type: ignore[attr-defined]

    dirs = rc.resolve_screen_dirs(str(ctx), str(synced))
    assert dirs.screen == str(synced)
    assert dirs.cases == str(ctx)
    assert dirs.ic == str(ctx)

    def app(context_dir: str) -> None:
        from adapters.visualization.tabs import research_candidates as rc2

        rc2.render(reports_dir=context_dir)

    at = AppTest.from_function(app, default_timeout=60, args=(str(ctx),)).run()
    assert not at.exception, at.exception
    caps = [str(c.value) for c in at.caption]
    assert any(c.startswith(f"Screen from 2026-07-20 · {synced}") for c in caps)
    html = " ".join(str(m.value) for m in at.markdown)
    assert "not cached yet" not in html
