"""Render-contract tests for the Research Candidates tab.

Guards:
- verdict-driven headline uses real diagnostics counts (no fabricated "discipline working")
- UNDER_POWERED path surfaces "under-powered" when history coverage is thin
- HAS_CANDIDATES path surfaces cleared count
- EARNED_ABSTENTION path surfaces "working as designed" and never the old false copy
- Graceful fallback when diagnostics key absent (old cached JSON)
"""

from __future__ import annotations

import json
from typing import Any

import pytest


@pytest.fixture(autouse=True)
def _no_synced_screens(tmp_path: Any, monkeypatch: Any) -> None:
    """Keep tests hermetic: ignore any locally synced data/reports screens."""
    from adapters.visualization.tabs import research_candidates as rc

    monkeypatch.setattr(rc, "SYNCED_SCREENS_DIR", str(tmp_path / "no_synced"))


# ---------------------------------------------------------------------------
# Shared FakeSt — reused across verdict-contract tests
# ---------------------------------------------------------------------------


class _FakeCol:
    def __enter__(self) -> "_FakeCol":
        return self

    def __exit__(self, *a: object) -> bool:
        return False


class _FakeSt:
    session_state: dict[str, object] = {}

    def __init__(self) -> None:
        self._captured: list[str] = []

    def markdown(self, body: object, **k: object) -> None:
        self._captured.append(str(body))

    def dataframe(self, *a: object, **k: object) -> None:
        self._captured.append("DATAFRAME")

    def divider(self) -> None:
        pass

    def caption(self, *a: object, **k: object) -> None:
        pass

    def subheader(self, *a: object, **k: object) -> None:
        pass

    def title(self, *a: object, **k: object) -> None:
        pass

    def info(self, *a: object, **k: object) -> None:
        pass

    def warning(self, *a: object, **k: object) -> None:
        pass

    def error(self, *a: object, **k: object) -> None:
        pass

    def text_area(self, *a: object, **k: object) -> str:
        return ""

    def file_uploader(self, *a: object, **k: object) -> None:
        return None

    def button(self, *a: object, **k: object) -> bool:
        return False

    def columns(self, n: object, **k: object) -> "list[_FakeCol]":
        count = n if isinstance(n, int) else len(n)  # type: ignore[arg-type]
        return [_FakeCol() for _ in range(count)]

    def expander(self, *a: object, **k: object) -> "_FakeCol":
        return _FakeCol()

    def container(self, *a: object, **k: object) -> "_FakeCol":
        return _FakeCol()

    def radio(self, *a: object, **k: object) -> str:
        return "By reason"

    def segmented_control(self, *a: object, **k: object) -> str:
        return "By reason"

    def toggle(self, *a: object, **k: object) -> bool:
        return bool(k.get("value", False))

    def spinner(self, *a: object, **k: object) -> "_FakeCol":
        return _FakeCol()

    def fragment(self, func: object = None, **k: object) -> object:
        return func if callable(func) else (lambda f: f)

    def progress(self, *a: object, **k: object) -> "_FakeSt":
        return self

    def plotly_chart(self, *a: object, **k: object) -> None:
        pass

    def metric(self, *a: object, **k: object) -> None:
        pass

    def empty(self) -> "_FakeSt":
        return self

    @property
    def joined(self) -> str:
        return " ".join(self._captured)


def _write_screen(tmp_path: Any, filename: str, payload: dict[str, Any]) -> None:
    (tmp_path / filename).write_text(json.dumps(payload))


# ---------------------------------------------------------------------------
# Verdict-contract: HAS_CANDIDATES — cleared count visible, no false copy
# ---------------------------------------------------------------------------


def test_has_candidates_verdict_shows_cleared_count(
    tmp_path: Any, monkeypatch: Any
) -> None:
    """diagnostics(512,490,300,70) → '70' visible; 'discipline working' absent."""
    from adapters.visualization.tabs import research_candidates as rc

    _write_screen(
        tmp_path,
        "screen_2026-06-13.json",
        {
            "as_of": "2026-06-13",
            "universe_size": 512,
            "abstained": False,
            "diagnostics": {
                "scanned": 512,
                "had_history": 490,
                "above_trend": 300,
                "cleared": 70,
            },
            "candidates": [
                {
                    "ticker": "AAPL",
                    "composite": 0.85,
                    "why": "cheap",
                    "label": "RESEARCH_ONLY",
                    "factor_scores": [
                        {"name": "value", "percentile": 0.9, "contribution": 0.3}
                    ],
                    "trend_health": 0.7,
                }
            ],
        },
    )

    fake = _FakeSt()
    monkeypatch.setattr(rc, "st", fake)
    rc.render(reports_dir=str(tmp_path))

    assert "70" in fake.joined, "'70' (cleared count) must appear in rendered output"
    assert (
        "discipline working" not in fake.joined.lower()
    ), "False 'discipline working' copy must not appear"
    # S3 redesign: cleared count now appears in the footer ledger (CLEARED 70)
    # and in the "of N that cleared" tile sub-caption
    assert (
        "cleared" in fake.joined.lower()
    ), "HAS_CANDIDATES must render 'cleared' count somewhere (ledger or tile)"


# ---------------------------------------------------------------------------
# Verdict-contract: UNDER_POWERED — under-powered copy when thin history
# ---------------------------------------------------------------------------


def test_under_powered_verdict_shows_under_powered(
    tmp_path: Any, monkeypatch: Any
) -> None:
    """diagnostics(512,20,0,0) → 'under-powered' visible; 'discipline working' absent."""
    from adapters.visualization.tabs import research_candidates as rc

    _write_screen(
        tmp_path,
        "screen_2026-06-13.json",
        {
            "as_of": "2026-06-13",
            "universe_size": 512,
            "abstained": False,
            "diagnostics": {
                "scanned": 512,
                "had_history": 20,
                "above_trend": 0,
                "cleared": 0,
            },
            "candidates": [],
        },
    )

    fake = _FakeSt()
    monkeypatch.setattr(rc, "st", fake)
    monkeypatch.setattr(
        rc, "load_combined_screen", lambda dirs: rc.load_latest_screened(dirs[0])
    )
    rc.render(reports_dir=str(tmp_path))

    assert (
        "under-powered" in fake.joined.lower()
    ), "'under-powered' must appear in rendered output for thin-history screen"
    assert (
        "discipline working" not in fake.joined.lower()
    ), "False 'discipline working' copy must not appear on UNDER_POWERED path"


# ---------------------------------------------------------------------------
# Verdict-contract: EARNED_ABSTENTION — correct copy, no false copy
# ---------------------------------------------------------------------------


def test_earned_abstention_verdict_shows_correct_copy(
    tmp_path: Any, monkeypatch: Any
) -> None:
    """diagnostics(512,490,300,0) → 'working as designed'; 'discipline working' absent."""
    from adapters.visualization.tabs import research_candidates as rc

    _write_screen(
        tmp_path,
        "screen_2026-06-13.json",
        {
            "as_of": "2026-06-13",
            "universe_size": 512,
            "abstained": True,
            "diagnostics": {
                "scanned": 512,
                "had_history": 490,
                "above_trend": 300,
                "cleared": 0,
            },
            "candidates": [],
        },
    )

    fake = _FakeSt()
    monkeypatch.setattr(rc, "st", fake)
    monkeypatch.setattr(
        rc, "load_combined_screen", lambda dirs: rc.load_latest_screened(dirs[0])
    )
    rc.render(reports_dir=str(tmp_path))

    assert (
        "working as designed" in fake.joined.lower()
    ), "'working as designed' must appear for EARNED_ABSTENTION verdict"
    assert (
        "discipline working" not in fake.joined.lower()
    ), "False 'discipline working' copy must not appear on EARNED_ABSTENTION path"


# ---------------------------------------------------------------------------
# Graceful fallback: no diagnostics key (old cached JSON) — no crash, no false copy
# ---------------------------------------------------------------------------


def test_no_diagnostics_fallback_no_crash_no_false_copy(
    tmp_path: Any, monkeypatch: Any
) -> None:
    """Old JSON without 'diagnostics' key must not crash and must not emit false copy."""
    from adapters.visualization.tabs import research_candidates as rc

    _write_screen(
        tmp_path,
        "screen_2026-06-10.json",
        {
            "as_of": "2026-06-10",
            "universe_size": 430,
            "abstained": False,
            "candidates": [],
            # no 'diagnostics' key — simulates pre-threading cached JSON
        },
    )

    fake = _FakeSt()
    monkeypatch.setattr(rc, "st", fake)
    monkeypatch.setattr(
        rc, "load_combined_screen", lambda dirs: rc.load_latest_screened(dirs[0])
    )
    rc.render(reports_dir=str(tmp_path))  # must not raise

    assert (
        "discipline working" not in fake.joined.lower()
    ), "False 'discipline working' copy must not appear even for old JSON without diagnostics"
    assert (
        "working as designed" not in fake.joined.lower()
    ), "Fallback must not claim 'working as designed' — we don't know if names were scored"
    assert (
        "discipline" not in fake.joined.lower()
    ), "Fallback must not emit 'discipline' copy — verdict is unknown for old cached JSON"
    assert (
        "diagnostics unavailable" in fake.joined.lower()
    ), "Fallback must render a neutral 'diagnostics unavailable' message for old cached JSON"


# ---------------------------------------------------------------------------
# Original tests below (unchanged)
# ---------------------------------------------------------------------------


def test_research_candidates_source_has_no_forbidden_words():
    import inspect

    from adapters.visualization.tabs import research_candidates
    from domain.fit import FORBIDDEN_WORDS

    src = inspect.getsource(research_candidates).lower()
    for word in FORBIDDEN_WORDS:
        assert word not in src, f"forbidden word {word!r} in research_candidates source"


def test_render_with_screen_fixture(tmp_path):  # type: ignore[no-untyped-def]
    (tmp_path / "screen_2026-06-13.json").write_text(
        json.dumps(
            {
                "as_of": "2026-06-13",
                "universe_size": 430,
                "abstained": False,
                "candidates": [
                    {
                        "ticker": "ABC",
                        "composite": 0.71,
                        "why": "cheap vs sector",
                        "label": "RESEARCH_ONLY",
                        "factor_scores": [{"name": "value", "percentile": 0.88}],
                    }
                ],
            }
        )
    )
    from adapters.visualization.tabs import research_candidates

    research_candidates.render(reports_dir=str(tmp_path))


def test_render_empty_dir_no_raise(tmp_path):  # type: ignore[no-untyped-def]
    from adapters.visualization.tabs import research_candidates

    research_candidates.render(reports_dir=str(tmp_path))


def test_render_abstained_false_no_candidates_no_raise(tmp_path):  # type: ignore[no-untyped-def]
    """abstained=false but candidates=[] (eligibility filtered all out) must render abstention card."""
    (tmp_path / "screen_2026-06-11.json").write_text(
        json.dumps(
            {
                "as_of": "2026-06-11",
                "universe_size": 512,
                "abstained": False,
                "candidates": [],
            }
        )
    )
    from adapters.visualization.tabs import research_candidates

    research_candidates.render(reports_dir=str(tmp_path))


def test_render_with_history_no_raise(tmp_path):  # type: ignore[no-untyped-def]
    import json

    (tmp_path / "screen_2026-06-08.json").write_text(
        json.dumps(
            {
                "as_of": "2026-06-08",
                "universe_size": 512,
                "candidates": [],
                "abstained": True,
            }
        )
    )
    from adapters.visualization.tabs import research_candidates

    research_candidates.render(reports_dir=str(tmp_path))


def test_upload_section_renders_on_abstention_week(tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    """Prove that history strip + upload section render even on abstention weeks.

    Before the fix, an early `return` on the no-candidates path meant lines after
    it (the history strip and 'Check your own list' block) were never reached.
    This test would have FAILED pre-fix because 'Check your own list' would never
    appear in captured_md.
    """
    import json

    from adapters.visualization.tabs import research_candidates as rc

    # Abstention screen (0 candidates) — the current production reality.
    (tmp_path / "screen_2026-06-12.json").write_text(
        json.dumps(
            {
                "as_of": "2026-06-12",
                "universe_size": 512,
                "candidates": [],
                "abstained": True,
            }
        )
    )

    captured_md: list[str] = []

    class FakeCol:
        def __enter__(self) -> "FakeCol":
            return self

        def __exit__(self, *a: object) -> bool:
            return False

    class FakeSt:
        session_state: dict[str, object] = {}

        def markdown(self, body: object, **k: object) -> None:
            captured_md.append(str(body))

        def dataframe(self, *a: object, **k: object) -> None:
            captured_md.append("DATAFRAME")

        def divider(self) -> None:
            pass

        def caption(self, *a: object, **k: object) -> None:
            pass

        def subheader(self, *a: object, **k: object) -> None:
            pass

        def title(self, *a: object, **k: object) -> None:
            pass

        def info(self, *a: object, **k: object) -> None:
            pass

        def warning(self, *a: object, **k: object) -> None:
            pass

        def error(self, *a: object, **k: object) -> None:
            pass

        def text_area(self, *a: object, **k: object) -> str:
            return ""

        def file_uploader(self, *a: object, **k: object) -> None:
            return None

        def button(self, *a: object, **k: object) -> bool:
            return False

        def columns(self, n: object, **k: object) -> list[FakeCol]:
            count = n if isinstance(n, int) else len(n)  # type: ignore[arg-type]
            return [FakeCol() for _ in range(count)]

        def expander(self, *a: object, **k: object) -> FakeCol:
            return FakeCol()

        def container(self, *a: object, **k: object) -> FakeCol:
            return FakeCol()

        def radio(self, *a: object, **k: object) -> str:
            return "By reason"

        def segmented_control(self, *a: object, **k: object) -> str:
            return "By reason"

        def toggle(self, *a: object, **k: object) -> bool:
            return bool(k.get("value", False))

        def spinner(self, *a: object, **k: object) -> "_FakeCol":
            return _FakeCol()

        def fragment(self, func: object = None, **k: object) -> object:
            return func if callable(func) else (lambda f: f)

        def progress(self, *a: object, **k: object) -> "FakeSt":
            return self

        def plotly_chart(self, *a: object, **k: object) -> None:
            pass

        def metric(self, *a: object, **k: object) -> None:
            pass

        def empty(self) -> "FakeSt":
            return self

    monkeypatch.setattr(rc, "st", FakeSt())
    rc.render(reports_dir=str(tmp_path))

    joined = " ".join(captured_md)
    # Upload section must be reachable past the former early-return on abstention.
    # (Header copy is now "Have your own names? Check them" in Home tokens.)
    assert (
        "Have your own names" in joined or "evidence card" in joined
    ), "Zone 2 'check your own names' section was not reached on abstention week"
    # 2026-07-13: the screen-history table was relocated back onto the screener
    # itself (it's about live screener operations, not a killed hypothesis) —
    # it now renders directly in Zone ①, and Zone ③ no longer points to Trust.
    assert "Screen history" in joined, "Screen-history table must render in Zone ①"
    assert "Trust tab" not in joined, "Zone ③ must not point back to Trust anymore"
    assert (
        "DATAFRAME" not in joined
    ), "Screen history renders as a markdown table, not st.dataframe"


# ---------------------------------------------------------------------------
# Task 6: 4-factor rich candidate cards
# ---------------------------------------------------------------------------

_FOUR_FACTOR_SCREEN = {
    "as_of": "2026-06-13",
    "universe_size": 512,
    "abstained": False,
    "diagnostics": {
        "scanned": 512,
        "had_history": 490,
        "above_trend": 300,
        "cleared": 70,
    },
    "candidates": [
        {
            "ticker": "NVDA",
            "composite": 1.45,
            "trend_health": 0.82,
            "label": "RESEARCH_ONLY",
            "why": "strong momentum + cheap on value",
            # quality raised to p=0.80 so NVDA qualifies for Quality compounders
            "factor_scores": [
                {
                    "name": "momentum",
                    "value": 1.82,
                    "percentile": 0.91,
                    "contribution": 0.35,
                },
                {
                    "name": "revision",
                    "value": 0.64,
                    "percentile": 0.73,
                    "contribution": 0.18,
                },
                {
                    "name": "quality",
                    "value": 0.81,
                    "percentile": 0.80,
                    "contribution": 0.22,
                },
                {
                    "name": "value",
                    "value": -0.31,
                    "percentile": 0.38,
                    "contribution": 0.25,
                },
            ],
        }
    ],
}

_MISSING_REVISION_SCREEN = {
    "as_of": "2026-06-13",
    "universe_size": 512,
    "abstained": False,
    "diagnostics": {
        "scanned": 512,
        "had_history": 490,
        "above_trend": 300,
        "cleared": 70,
    },
    "candidates": [
        {
            "ticker": "KO",
            "composite": 0.92,
            "trend_health": 0.71,
            "label": "RESEARCH_ONLY",
            "why": "cheap on value",
            "factor_scores": [
                {
                    "name": "momentum",
                    "value": 0.55,
                    "percentile": 0.62,
                    "contribution": 0.30,
                },
                # revision intentionally absent — should render as DATA-GAP
                # quality raised to p=0.80 so KO qualifies for Quality compounders
                {
                    "name": "quality",
                    "value": 0.81,
                    "percentile": 0.80,
                    "contribution": 0.35,
                },
                {
                    "name": "value",
                    "value": 1.10,
                    "percentile": 0.88,
                    "contribution": 0.35,
                },
            ],
        }
    ],
}


def test_four_factor_card_shows_all_factor_names(
    tmp_path: Any, monkeypatch: Any
) -> None:
    """All 4 factor names must appear in rendered output for a full-data candidate."""
    from adapters.visualization.tabs import research_candidates as rc

    _write_screen(tmp_path, "screen_2026-06-13.json", _FOUR_FACTOR_SCREEN)

    fake = _FakeSt()
    monkeypatch.setattr(rc, "st", fake)
    rc.render(reports_dir=str(tmp_path))

    joined = fake.joined.lower()
    # revision is now displayed as "analyst spread" (honest label rename — spec §3)
    for factor in ("momentum", "analyst spread", "quality", "value"):
        assert (
            factor in joined
        ), f"Factor '{factor}' not found in rendered candidate card"


def test_four_factor_card_composite_labelled_not_a_forecast(
    tmp_path: Any, monkeypatch: Any
) -> None:
    """Composite must be labelled as 'not a forecast' (or equivalent phrase)."""
    from adapters.visualization.tabs import research_candidates as rc

    _write_screen(tmp_path, "screen_2026-06-13.json", _FOUR_FACTOR_SCREEN)

    fake = _FakeSt()
    monkeypatch.setattr(rc, "st", fake)
    rc.render(reports_dir=str(tmp_path))

    joined = fake.joined.lower()
    assert (
        "not a forecast" in joined
    ), "Composite must be labelled with 'not a forecast' to prevent misreading as a buy signal"


def test_missing_revision_renders_data_gap(tmp_path: Any, monkeypatch: Any) -> None:
    """A candidate missing 'revision' in factor_scores must show DATA-GAP, never a number."""
    from adapters.visualization.tabs import research_candidates as rc

    _write_screen(tmp_path, "screen_2026-06-13.json", _MISSING_REVISION_SCREEN)

    fake = _FakeSt()
    monkeypatch.setattr(rc, "st", fake)
    rc.render(reports_dir=str(tmp_path))

    joined = fake.joined.lower()
    # DATA-GAP or data-gap must appear
    assert (
        "data-gap" in joined or "data gap" in joined
    ), "Missing revision factor must render as DATA-GAP, not a fabricated number"
    # Revision is now displayed as "analyst spread" (honest rename — spec §3).
    # The row must appear even when data is missing.
    assert (
        "analyst spread" in joined
    ), "Analyst dispersion (revision) row must appear even when data is missing"


def test_candidate_card_has_no_buy_sell_words(tmp_path: Any, monkeypatch: Any) -> None:
    """No buy/sell language must appear anywhere in rendered candidate cards."""
    from adapters.visualization.tabs import research_candidates as rc

    _write_screen(tmp_path, "screen_2026-06-13.json", _FOUR_FACTOR_SCREEN)

    fake = _FakeSt()
    monkeypatch.setattr(rc, "st", fake)
    monkeypatch.setattr(
        rc, "load_combined_screen", lambda dirs: rc.load_latest_screened(dirs[0])
    )
    rc.render(reports_dir=str(tmp_path))

    joined = fake.joined.lower()
    for forbidden in ("buy", "sell"):
        assert (
            forbidden not in joined
        ), f"Forbidden word '{forbidden}' must not appear in candidate card output"


def test_candidate_card_shows_research_read_and_do_next(
    tmp_path: Any, monkeypatch: Any
) -> None:
    """Rich card must include a 'What this tells you' and a 'Do next' section."""
    from adapters.visualization.tabs import research_candidates as rc

    _write_screen(tmp_path, "screen_2026-06-13.json", _FOUR_FACTOR_SCREEN)

    fake = _FakeSt()
    monkeypatch.setattr(rc, "st", fake)
    rc.render(reports_dir=str(tmp_path))

    joined = fake.joined.lower()
    # S3 redesign: "What this tells you" → "plain read:" + "Do next"
    assert (
        "plain read" in joined or "do next" in joined
    ), "Card must include a plain-language read or 'Do next' step"
    assert "do next" in joined, "'Do next' research step must appear in candidate card"


# ---------------------------------------------------------------------------
# Task 6 BLOCKING FIX: value==0.0 & percentile==0.0 is a DATA-GAP (real shape)
# ---------------------------------------------------------------------------

# The REAL data shape: all 4 factor dicts are PRESENT in factor_scores but
# revision has value=0.0, percentile=0.0, contribution=0.0 — produced by
# evidence_screen_use_case.py when analyst revision coverage is absent.
# Pre-fix: renders "+0.00 · p0/100" (fabricated-looking zero).
# Post-fix: renders DATA-GAP (muted), never "+0.00" or "p0".

_ZERO_REVISION_SCREEN = {
    "as_of": "2026-06-13",
    "universe_size": 512,
    "abstained": False,
    "diagnostics": {
        "scanned": 512,
        "had_history": 490,
        "above_trend": 300,
        "cleared": 70,
    },
    "candidates": [
        {
            "ticker": "MCD",
            "composite": 0.88,
            "trend_health": 0.65,
            "label": "RESEARCH_ONLY",
            "why": "solid quality signal",
            # All 4 factor dicts PRESENT — revision is all-zeros (no analyst coverage)
            # quality raised to p=0.80 so MCD qualifies for Quality compounders bucket
            # and the factor rows render in the card
            "factor_scores": [
                {
                    "name": "momentum",
                    "value": 0.72,
                    "percentile": 0.68,
                    "contribution": 0.30,
                },
                {
                    "name": "revision",
                    "value": 0.0,
                    "percentile": 0.0,
                    "contribution": 0.0,
                },
                {
                    "name": "quality",
                    "value": 0.81,
                    "percentile": 0.80,
                    "contribution": 0.35,
                },
                {
                    "name": "value",
                    "value": 0.38,
                    "percentile": 0.55,
                    "contribution": 0.35,
                },
            ],
        }
    ],
}

# A separate fixture to confirm a REAL mid-pack factor (value=0.0 but percentile!=0.0)
# is NOT treated as a gap — only the AND of both being 0.0 is a gap.
_REAL_ZERO_VALUE_SCREEN = {
    "as_of": "2026-06-13",
    "universe_size": 512,
    "abstained": False,
    "diagnostics": {
        "scanned": 512,
        "had_history": 490,
        "above_trend": 300,
        "cleared": 70,
    },
    "candidates": [
        {
            "ticker": "IBM",
            "composite": 0.77,
            "trend_health": 0.50,
            "label": "RESEARCH_ONLY",
            "why": "mixed signals",
            # quality raised to p=0.80 so IBM qualifies for Quality compounders bucket
            "factor_scores": [
                {
                    "name": "momentum",
                    "value": 0.72,
                    "percentile": 0.68,
                    "contribution": 0.30,
                },
                # revision: value exactly 0.0 but percentile=0.5 — legitimately mid-pack
                {
                    "name": "revision",
                    "value": 0.0,
                    "percentile": 0.5,
                    "contribution": 0.10,
                },
                {
                    "name": "quality",
                    "value": 0.81,
                    "percentile": 0.80,
                    "contribution": 0.35,
                },
                {
                    "name": "value",
                    "value": 0.38,
                    "percentile": 0.55,
                    "contribution": 0.35,
                },
            ],
        }
    ],
}


def test_zero_value_and_zero_pct_revision_renders_data_gap(
    tmp_path: Any, monkeypatch: Any
) -> None:
    """A factor with value==0.0 AND percentile==0.0 must show DATA-GAP, never '+0.00' or 'p0'.

    This is the REAL missing-coverage shape from evidence_screen_use_case.py — it never
    emits None, it emits all-zeros. Pre-fix: renders '+0.00 · p0/100' (fabricated).
    Post-fix: renders DATA-GAP (muted).
    """
    from adapters.visualization.tabs import research_candidates as rc

    _write_screen(tmp_path, "screen_2026-06-13.json", _ZERO_REVISION_SCREEN)

    fake = _FakeSt()
    monkeypatch.setattr(rc, "st", fake)
    rc.render(reports_dir=str(tmp_path))

    joined = fake.joined
    joined_lower = joined.lower()

    # DATA-GAP must appear (case-insensitive match for data-gap or data gap)
    assert (
        "data-gap" in joined_lower
        or "data gap" in joined_lower
        or "n/a" in joined_lower
    ), (
        "Revision with value==0.0 and percentile==0.0 must render DATA-GAP (no analyst coverage), "
        f"but got: {joined!r}"
    )

    # Must NOT show the fabricated-looking "+0.00" for revision
    assert "+0.00" not in joined, (
        "Revision with value==0.0 and percentile==0.0 must NOT render '+0.00' — "
        f"that is a fabricated-looking zero. Got: {joined!r}"
    )

    # Must NOT show "p0/100" for revision
    assert "p0/100" not in joined, (
        "Revision with value==0.0 and percentile==0.0 must NOT render 'p0/100' — "
        f"that is fabricated. Got: {joined!r}"
    )


def test_zero_value_nonzero_pct_revision_is_not_a_gap(
    tmp_path: Any, monkeypatch: Any
) -> None:
    """A factor with value==0.0 but percentile==0.5 is a REAL mid-pack factor — NOT a gap.

    The AND condition (value==0.0 AND percentile==0.0) must not mis-detect a
    legitimate zero-z-score name with a real percentile rank.
    """
    from adapters.visualization.tabs import research_candidates as rc

    _write_screen(tmp_path, "screen_2026-06-13.json", _REAL_ZERO_VALUE_SCREEN)

    fake = _FakeSt()
    monkeypatch.setattr(rc, "st", fake)
    rc.render(reports_dir=str(tmp_path))

    joined = fake.joined

    # revision row must render a numeric value, NOT DATA-GAP
    # percentile 0.5 → p50/100 should appear
    assert "p50" in joined, (
        "Revision with value==0.0 but percentile==0.5 is a real mid-pack factor — "
        f"must render p50, not DATA-GAP. Got: {joined!r}"
    )


# ---------------------------------------------------------------------------
# Task 3: maybe_render_gemini — privacy guard and lazy call
# ---------------------------------------------------------------------------


def test_gemini_skipped_when_not_local(monkeypatch: Any) -> None:
    """When is_local_runtime() is False, maybe_render_gemini returns empty or local note."""
    from adapters.visualization.tabs import research_candidates as rc

    monkeypatch.setattr(rc, "is_local_runtime", lambda: False)
    html = rc.maybe_render_gemini("SPG", facts={}, news=[])
    assert html == "" or "local" in html.lower()


def test_gemini_skipped_when_not_local_no_gemini_call(monkeypatch: Any) -> None:
    """When is_local_runtime() is False, GeminiNarratorAdapter.summarize_case is NOT called."""
    from adapters.visualization.tabs import research_candidates as rc

    called: list[str] = []

    class _SpyAdapter:
        def summarize_case(self, ctx: object) -> object:
            called.append("called")
            from domain.case_models import CaseResult

            return CaseResult((), (), True)

    monkeypatch.setattr(rc, "is_local_runtime", lambda: False)
    monkeypatch.setattr(rc, "_gemini_adapter", _SpyAdapter())
    rc.maybe_render_gemini("SPG", facts={}, news=[])
    assert (
        called == []
    ), "summarize_case must NOT be called when not local (privacy guard)"


def test_gemini_returns_html_when_local(monkeypatch: Any) -> None:
    """When is_local_runtime() is True, maybe_render_gemini returns the .gai HTML block."""
    from adapters.visualization.tabs import research_candidates as rc
    from domain.case_models import CasePoint, CaseResult

    class _StubAdapter:
        def summarize_case(self, ctx: object) -> CaseResult:
            return CaseResult(
                in_favor=(CasePoint("occupancy recovering", "reported"),),
                to_watch=(),
                data_gap=False,
            )

    monkeypatch.setattr(rc, "is_local_runtime", lambda: True)
    monkeypatch.setattr(rc, "_gemini_adapter", _StubAdapter())
    # Clear session state cache
    import streamlit as st

    st.session_state.pop("_gai_SPG", None)
    html = rc.maybe_render_gemini("SPG", facts={"occupancy": "recovering"}, news=[])
    assert "Google-AI read" in html
    assert "never an input" in html.lower()


def test_gemini_cached_in_session_state(monkeypatch: Any) -> None:
    """Second call for the same ticker uses session_state cache — adapter not called again."""
    from adapters.visualization.tabs import research_candidates as rc
    from domain.case_models import CasePoint, CaseResult

    call_count: list[int] = [0]

    class _CountingAdapter:
        def summarize_case(self, ctx: object) -> CaseResult:
            call_count[0] += 1
            return CaseResult(
                in_favor=(CasePoint("strong margins", "reported"),),
                to_watch=(),
                data_gap=False,
            )

    monkeypatch.setattr(rc, "is_local_runtime", lambda: True)
    monkeypatch.setattr(rc, "_gemini_adapter", _CountingAdapter())
    import streamlit as st

    st.session_state.pop("_gai_MSFT", None)

    rc.maybe_render_gemini("MSFT", facts={"revenue": "up"}, news=[])
    rc.maybe_render_gemini("MSFT", facts={"revenue": "up"}, news=[])
    assert (
        call_count[0] == 1
    ), "summarize_case must only be called once (cached after first call)"


def test_default_gemini_adapter_falls_back_to_template_without_api_key(
    monkeypatch: Any,
) -> None:
    """Regression guard: the module-level default adapter must resolve through
    select_case_summarizer() (Gemini-if-key-else-template), not hardcode the
    raw GeminiNarratorAdapter. The raw adapter always returns data_gap=True
    without GEMINI_API_KEY, which made the Screener's Google-AI read look
    permanently 'unavailable' in any local dev environment without a key."""
    import importlib

    from application.case_builder import TemplateCaseSummarizer

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    from adapters.visualization.tabs import research_candidates as rc

    importlib.reload(rc)
    try:
        assert isinstance(rc._gemini_adapter, TemplateCaseSummarizer)
    finally:
        importlib.reload(rc)


# ---------------------------------------------------------------------------
# Public sample book: cold-start reports_dir resolution + gated Run screener
# ---------------------------------------------------------------------------


def test_render_default_reports_dir_resolves_to_sample_on_cold_start(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """render() called with no explicit reports_dir (the real dashboard.py
    call) must resolve through the book-context resolver — data/sample on
    cold start, never a bare 'data/reports' default that ignores the
    session/sample distinction."""
    import streamlit as st

    from adapters.visualization.tabs import research_candidates as rc

    monkeypatch.setattr(st, "session_state", {}, raising=False)

    captured: dict[str, list[str]] = {}

    def fake_load_combined_screen(reports_dirs: list[str]) -> None:
        captured["reports_dirs"] = reports_dirs
        return None

    monkeypatch.setattr(rc, "load_combined_screen", fake_load_combined_screen)
    monkeypatch.setattr(st, "warning", lambda *a, **k: None)  # noqa: ARG005

    rc.render()

    assert captured["reports_dirs"] == ["data/sample", "data/sample/ca"]


def test_market_toggle_off_calls_load_combined_screen(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import streamlit as st

    from adapters.visualization.tabs import research_candidates as rc

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(st, "toggle", lambda *a, **k: False)
    monkeypatch.setattr(st, "warning", lambda *a, **k: None)  # noqa: ARG005

    captured: dict[str, object] = {}

    def fake_load_combined_screen(reports_dirs: list[str]) -> None:
        captured["combined_dirs"] = reports_dirs
        return None

    def fake_load_latest_screened(reports_dir: str) -> None:
        captured["screened_dir"] = reports_dir
        return None

    monkeypatch.setattr(rc, "load_combined_screen", fake_load_combined_screen)
    monkeypatch.setattr(rc, "load_latest_screened", fake_load_latest_screened)

    rc.render(reports_dir="data/sample")

    assert captured.get("combined_dirs") == ["data/sample", "data/sample/ca"]
    assert "screened_dir" not in captured


def test_market_toggle_on_calls_load_latest_screened_india(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import streamlit as st

    from adapters.visualization.tabs import research_candidates as rc

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(st, "toggle", lambda *a, **k: True)
    monkeypatch.setattr(st, "warning", lambda *a, **k: None)  # noqa: ARG005

    captured: dict[str, object] = {}

    def fake_load_combined_screen(reports_dirs: list[str]) -> None:
        captured["combined_dirs"] = reports_dirs
        return None

    def fake_load_latest_screened(reports_dir: str) -> None:
        captured["screened_dir"] = reports_dir
        return None

    monkeypatch.setattr(rc, "load_combined_screen", fake_load_combined_screen)
    monkeypatch.setattr(rc, "load_latest_screened", fake_load_latest_screened)

    rc.render(reports_dir="data/sample")

    assert captured.get("screened_dir") == "data/sample/in"
    assert "combined_dirs" not in captured


def test_market_toggle_on_india_propagates_reports_dir_downstream(
    monkeypatch,
) -> None:  # type: ignore[no-untyped-def]
    """India toggle must swap reports_dir itself (not just the screen load) so
    screen-history/IC-verdict reads also point at data/sample/in, not
    whatever reports_dir the tab was originally pointed at -- regression
    guard for a real bug found via manual verification: the Google-AI-read
    cache and screen history silently kept reading the US directory while
    India candidates were shown."""
    import streamlit as st

    from adapters.visualization.tabs import research_candidates as rc

    monkeypatch.setattr(st, "session_state", {}, raising=False)
    monkeypatch.setattr(st, "toggle", lambda *a, **k: True)
    monkeypatch.setattr(st, "warning", lambda *a, **k: None)  # noqa: ARG005

    monkeypatch.setattr(
        rc,
        "load_latest_screened",
        lambda reports_dir: {
            "as_of": "2026-07-17",
            "_source": "screen",
            "universe_size": 50,
            "candidates": [],
        },
    )

    captured: dict[str, str] = {}

    def fake_load_screen_history(reports_dir: str):  # type: ignore[no-untyped-def]
        captured["history_dir"] = reports_dir
        return []

    monkeypatch.setattr(rc, "load_screen_history", fake_load_screen_history)

    rc.render(reports_dir="data/sample")

    assert captured["history_dir"] == "data/sample/in"


def test_run_screener_gate_is_passive_display_for_visitors(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Item 5 of the Cloud deploy scaling design: visitors (not local runtime)
    get a passive "last updated" caption only — never a live-triggering
    button. The full-universe scan now runs on a schedule, not per-click."""
    import streamlit as st

    from adapters.visualization.book_context import UIBookContext
    from adapters.visualization.tabs import research_candidates as rc

    monkeypatch.setattr(rc, "is_local_runtime", lambda: False)
    monkeypatch.setattr(st, "session_state", {}, raising=False)
    captions: list[str] = []
    monkeypatch.setattr(
        st, "caption", lambda msg, **k: captions.append(msg)
    )  # noqa: ARG005

    button_calls: list[object] = []
    monkeypatch.setattr(
        st,
        "button",
        lambda *a, **k: (button_calls.append((a, k)), False)[1],  # noqa: ARG005
    )

    ctx = UIBookContext(
        book=[],
        is_sample=True,
        brief_path="data/sample/brief_summary.json",
        reports_dir="data/sample",
    )
    rc._render_run_screener_gate(ctx, 3)

    assert button_calls == [], "visitors must never see a live-triggering button"
    assert any("3 day" in c for c in captions)


def test_run_screener_gate_disabled_when_fresh(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A fresh (<1 day old) screen must render the Run button disabled (operator/local only)."""
    from unittest.mock import MagicMock

    import streamlit as st

    from adapters.visualization.book_context import UIBookContext
    from adapters.visualization.tabs import research_candidates as rc

    monkeypatch.setattr(rc, "is_local_runtime", lambda: True)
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
    rc._render_run_screener_gate(ctx, 0)

    assert captured_kwargs.get("disabled") is True


def test_run_screener_gate_blocks_a_second_independent_session_while_first_runs(  # type: ignore[no-untyped-def]
    monkeypatch,
) -> None:
    """The Cloud incident this fixes: st.session_state is per-visitor, so two
    different visitors (simulated here by two fresh session_state dicts) must
    NOT both be able to start a background screener run concurrently — the
    gate must be enforced process-globally, not per-session (mirrors
    weekly_brief.py's equivalent test for "Run brief")."""
    from unittest.mock import MagicMock

    import streamlit as st

    from adapters.visualization import run_gate
    from adapters.visualization.book_context import UIBookContext
    from adapters.visualization.tabs import research_candidates as rc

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
    monkeypatch.setattr(st, "info", lambda *a, **k: None)  # noqa: ARG005

    class _SyncThread:
        def __init__(self, target, daemon=True) -> None:  # type: ignore[no-untyped-def]
            self._target = target

        def start(self) -> None:
            self._target()

    monkeypatch.setattr(rc.threading, "Thread", _SyncThread)
    monkeypatch.setattr(
        rc, "_run_screen_candidates_cli", lambda report_dir: None
    )  # noqa: ARG005
    monkeypatch.setattr(rc, "is_local_runtime", lambda: True)

    # Reset global gate state so this test is isolated from others.
    run_gate.set_processing("screener", False)
    run_gate.set_last_run_ts("screener", None)  # type: ignore[arg-type]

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
        is_running=run_gate.is_processing("screener"),
        last_run_ts=run_gate.get_last_run_ts("screener"),
    )
    assert gate1.can_run is True, "visitor 1 should be able to run"

    # Visitor 1 clicks — this sets the GLOBAL processing flag while running,
    # and (since the fake thread runs synchronously) clears it once done, but
    # the last-run timestamp is now set globally.
    monkeypatch.setattr(st, "button", lambda *a, **k: True)  # noqa: ARG005
    rc._render_run_screener_gate(ctx, 3)

    # Visitor 2: a totally independent session (fresh session_state dict) —
    # must now be blocked by the global cooldown, not "ready" again.
    monkeypatch.setattr(st, "session_state", {}, raising=False)
    gate2 = run_gate.evaluate_run_gate(
        staleness_days=3,
        is_running=run_gate.is_processing("screener"),
        last_run_ts=run_gate.get_last_run_ts("screener"),
    )
    assert gate2.can_run is False
    assert gate2.reason == "cooldown", (
        "a second, independent visitor session must see the global cooldown "
        "from visitor 1's run, not a fresh 'ready' gate"
    )


def test_run_screener_button_triggers_session_scoped_background_run(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Clicking Run screener must never write into the shared data/reports/
    or committed data/sample/ — always a fresh session-scoped temp dir."""
    from unittest.mock import MagicMock

    import streamlit as st

    from adapters.visualization.book_context import UIBookContext
    from adapters.visualization.tabs import research_candidates as rc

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
    monkeypatch.setattr(st, "rerun", lambda: None)
    monkeypatch.setattr(rc, "is_local_runtime", lambda: True)

    run_calls: list[str] = []
    monkeypatch.setattr(
        rc,
        "_start_screener_run_background",
        lambda report_dir: run_calls.append(report_dir),
    )

    ctx = UIBookContext(
        book=[],
        is_sample=True,
        brief_path="data/sample/brief_summary.json",
        reports_dir="data/sample",
    )
    rc._render_run_screener_gate(ctx, 3)

    assert run_calls, "must trigger a background screener run"
    target = run_calls[0]
    assert target not in ("data/reports", "data/sample")
    from adapters.visualization.book_context import SESSION_SAMPLE_REFRESH_REPORTS_KEY

    assert st.session_state[SESSION_SAMPLE_REFRESH_REPORTS_KEY] == target


# ---------------------------------------------------------------------------
# build_screen_history_html — relocated here from trust.py (2026-07-13), since
# this table is about live screener operations, not a killed hypothesis; it
# belongs where the screener itself lives, not the credibility page.
# ---------------------------------------------------------------------------


def test_build_screen_history_html_contains_headers():  # type: ignore[no-untyped-def]
    """build_screen_history_html renders Date/Universe/Passed/Abstained headers."""
    from adapters.visualization.tabs.research_candidates import (
        build_screen_history_html,
    )

    history = [
        {
            "as_of": "2026-06-13",
            "universe_size": 512,
            "n_candidates": 15,
            "abstained": False,
        },
        {
            "as_of": "2026-06-06",
            "universe_size": 500,
            "n_candidates": 0,
            "abstained": True,
        },
    ]
    html = build_screen_history_html(history)
    assert "Universe" in html
    assert "Passed" in html
    assert "Abstained" in html


def test_build_screen_history_html_contains_heading():  # type: ignore[no-untyped-def]
    """build_screen_history_html output contains 'Screen history' or 'Past screens'."""
    from adapters.visualization.tabs.research_candidates import (
        build_screen_history_html,
    )

    history = [
        {
            "as_of": "2026-06-13",
            "universe_size": 512,
            "n_candidates": 15,
            "abstained": False,
        },
    ]
    html = build_screen_history_html(history)
    assert "Screen history" in html or "Past screens" in html


def test_build_screen_history_html_renders_row_data():  # type: ignore[no-untyped-def]
    """build_screen_history_html includes actual row values from history list."""
    from adapters.visualization.tabs.research_candidates import (
        build_screen_history_html,
    )

    history = [
        {
            "as_of": "2026-06-13",
            "universe_size": 512,
            "n_candidates": 15,
            "abstained": False,
        },
    ]
    html = build_screen_history_html(history)
    assert "2026-06-13" in html
    assert "512" in html
    assert "15" in html


def test_build_screen_history_html_empty_returns_string():  # type: ignore[no-untyped-def]
    """build_screen_history_html with empty list still returns a string (no crash)."""
    from adapters.visualization.tabs.research_candidates import (
        build_screen_history_html,
    )

    html = build_screen_history_html([])
    assert isinstance(html, str)


# ---------------------------------------------------------------------------
# build_zone3_html — must not claim history "lives on the Trust tab" now that
# the table renders directly above it, on this same page (2026-07-13 fix).
# ---------------------------------------------------------------------------


def test_build_zone3_html_does_not_reference_trust_tab():  # type: ignore[no-untyped-def]
    from adapters.visualization.tabs.research_candidates import build_zone3_html

    html = build_zone3_html()
    assert "Trust tab" not in html
    assert "Track record" in html
