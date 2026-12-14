"""Tests for My Portfolio tab — decision-card row rendering (Task 9).

The Holding domain model carries: symbol, quantity, purchase_price, purchase_date, notes.
Unrealized % is COMPUTED from live price vs purchase_price.
Verdict and why text are SOURCED from brief_summary.json.
There are NO 5-signal RAG arrays on the Holding model — that is an honest DATA-GAP.

Test harness pattern mirrors test_weekly_brief_tab.py / test_risk_tab.py:
  - patch st.markdown to capture rendered HTML
  - assert structural invariants without starting Streamlit
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Glossary — new terms used in decision-card rows must be registered
# ---------------------------------------------------------------------------


def test_glossary_has_position_verdict_terms() -> None:
    """Verdict-framing terms used in position cards must be in the glossary."""
    from adapters.visualization.components.glossary import GLOSSARY

    assert "Trim flag" in GLOSSARY, "'Trim flag' must be registered in glossary"
    assert "Reduce flag" in GLOSSARY, "'Reduce flag' must be registered in glossary"
    assert "Hold flag" in GLOSSARY, "'Hold flag' must be registered in glossary"


# ---------------------------------------------------------------------------
# P2b-1 Task 10: My Portfolio defers to the weekly review
# ---------------------------------------------------------------------------


def _review_with_advice(advice: list[dict[str, object]]):  # type: ignore[no-untyped-def]
    import dataclasses

    from adapters.visualization.data_loader import load_weekly_review

    review = load_weekly_review("data/sample/weekly_review.json")
    assert review is not None
    return dataclasses.replace(review, preview_advice=tuple(advice))


_MU_STOP = {
    "key": "2026-12-13|stop_adding|MU|None",
    "kind": "stop_adding",
    "ticker": "MU",
    "reason": "MU is 16.5% of the book (soft limit 10%); stop adding.",
}


def test_book_act_on_count_counts_preview_stop_adding() -> None:
    import adapters.visualization.tabs.positions as positions

    review = _review_with_advice([_MU_STOP])
    assert positions._book_act_on_count(True, review) == 1
    assert positions._book_act_on_count(True, None) == 0


def test_glance_verdict_uses_concentration_status() -> None:
    import adapters.visualization.tabs.positions as positions

    review = _review_with_advice([])
    status = positions._concentration_status(review)
    assert status["V"] == "trim"
    assert status["JPM"] == "stop adding"
    assert status.get("NOT_IN_REVIEW") is None
    assert positions._concentration_status(None) == {}


def test_render_shows_act_on_and_no_own_verdict(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from streamlit.testing.v1 import AppTest

    import adapters.visualization.price_cache as pc

    monkeypatch.setattr(pc, "batch_fetch_prices", lambda t: {})
    monkeypatch.setattr(pc, "fetch_ticker_info", lambda t: {})
    import adapters.visualization.data_loader as dl

    review = _review_with_advice([_MU_STOP])
    monkeypatch.setattr(dl, "load_weekly_review", lambda *a, **k: review)

    def app() -> None:
        from adapters.visualization.tabs import positions

        positions.render()

    at = AppTest.from_function(app, default_timeout=60).run()
    assert not at.exception
    html = " ".join(m.value for m in at.markdown)
    assert "Act on" in html
    assert ">1<" in html
    # the hero's Act on tile already points to Home; no sentence box restates it
    assert "Actions and research for this week are on Home." not in html
    assert "Nothing needs review" not in html
    assert "discipline rule" not in html
    assert "Needs review" not in html


def test_book_act_on_count_owner_path_counts_live_trim(
    tmp_path, monkeypatch  # type: ignore[no-untyped-def]
) -> None:
    import json

    import adapters.visualization.advisor_view as av
    import adapters.visualization.tabs.positions as positions

    trim = {
        "key": "2026-12-13|trim|MU|TFSA",
        "kind": "trim",
        "ticker": "MU",
        "account_type": "TFSA",
        "reason": "MU is 16.5% of the book.",
        "as_of": "2026-12-13",
    }
    (tmp_path / "advice.jsonl").write_text(json.dumps(trim) + "\n")
    monkeypatch.setattr(av, "ledger_source", lambda: (str(tmp_path), None))
    monkeypatch.setattr(av, "owner_view_allowed", lambda *a, **k: True)

    assert positions._book_act_on_count(False, None) == 1


_TREND_TOKENS = ("TRIM", "REDUCE", "REVIEW", "Discipline review", "trend-break rule")


def test_table_and_inspect_show_concentration_not_trend_verdict(  # type: ignore[no-untyped-def]
    monkeypatch,
) -> None:
    """Final review I2: the holdings table and the inspect panel read the
    concentration status (ADR-069), never the trend verdict, for the committed
    sample brief — which carries TRIM/REDUCE verdicts and why text."""
    from streamlit.testing.v1 import AppTest

    import adapters.visualization.components.portfolio_detail as pdm
    import adapters.visualization.price_cache as pc
    from application.evidence_card import EvidenceCard

    monkeypatch.setattr(pc, "batch_fetch_prices", lambda t: {})
    monkeypatch.setattr(pc, "fetch_ticker_info", lambda t: {})
    monkeypatch.setattr(
        pdm, "fetch_card", lambda t: EvidenceCard(ticker=t, signals=(), sparkline=())
    )
    monkeypatch.setattr(pdm, "fetch_prices", lambda t: {})
    monkeypatch.setattr(pdm, "fetch_price_history", lambda t: {})
    case_calls: list[dict[str, object]] = []

    def fake_case(ticker, card, **kw):  # type: ignore[no-untyped-def]
        case_calls.append(kw)
        return None

    monkeypatch.setattr(pdm, "resolve_case", fake_case)

    def app() -> None:
        import streamlit as st

        from adapters.visualization.tabs import positions

        st.session_state["pf_inspect_ticker"] = "NVDA"
        st.session_state["pf_inspect_picker"] = "NVDA"
        positions.render()

    at = AppTest.from_function(app, default_timeout=60).run()
    assert not at.exception
    blobs = [m.value for m in at.markdown]
    table = next(b for b in blobs if b.startswith("<table"))
    assert "Concentration" in table
    assert ">Verdict<" not in table
    card = next(b for b in blobs if "dc-card-inner" in b)
    header = next(b for b in blobs if "% of book" in b and "NVDA" in b)
    for blob in (table, card, header):
        for token in _TREND_TOKENS:
            assert token not in blob, (token, blob[:300])
    assert case_calls, "the inspect panel must still fetch the case"
    for kw in case_calls:
        prompt = f"{kw.get('verdict', '')} {kw.get('why', '')}"
        for token in _TREND_TOKENS:
            assert token not in prompt, (token, prompt)
