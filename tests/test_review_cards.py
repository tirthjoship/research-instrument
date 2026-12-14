"""Weekly review page builders (P2b-1 Task 9): pure HTML, tested on output."""

from __future__ import annotations

import inspect
import json
import re
from dataclasses import replace
from datetime import date
from pathlib import Path

from adapters.visualization.components import review_cards as rc
from application.weekly_review_use_case import (
    HoldingFacts,
    IdeaShell,
    WeeklyReview,
    review_from_dict,
)
from domain.clustering import Cluster
from domain.money_flow import FlowFacts
from domain.variance_decomposition import VarianceSplit

_SAMPLE = Path("data/sample/weekly_review.json")


def _sample() -> WeeklyReview:
    return review_from_dict(json.loads(_SAMPLE.read_text()))


def _facts(**kw: object) -> HoldingFacts:
    base = HoldingFacts(
        ticker="AAA",
        weight=0.12,
        sector="Financials",
        cluster_id=1,
        below_trend=False,
        unrealized_pct=0.25,
        split=VarianceSplit(0.30, 0.20, 0.05, 0.05, 0.40),
        flow=FlowFacts(
            ticker="AAA",
            facts_as_of=date(2026, 12, 13),
            inst_held_pct=72.0,
            inst_top_holders_change_pct=1.8,
            inst_report_date=date(2026, 9, 30),
            insider_net_shares_6m=-12000.0,
            short_pct_float=0.025,
            short_change_pct=0.10,
            short_as_of=date(2026, 11, 29),
            put_call_oi=0.8,
            next_earnings=date(2027, 1, 26),
        ),
        rel_accumulation=1.2,
        concentration="trim",
        stake=0.5,
        rank=1,
    )
    return replace(base, **kw)  # type: ignore[arg-type]


_EMPTY_FLOW = FlowFacts(ticker="AAA", facts_as_of=date(2026, 12, 13))
_CLUSTER = Cluster(1, ("AAA", "BBB"), 0.71, 0.34)


def _text(html: str) -> str:
    return re.sub(r"<[^>]+>", " ", html)


# --- header ---------------------------------------------------------------


def test_header_shows_regime_numbers_and_gaps() -> None:
    html = rc.review_header_html("2026-12-13", "NEUTRAL", 3.2, 0.63, 5.2, 1.16, 2)
    assert "2026-12-13" in html and "NEUTRAL" in html
    assert "+3.2%" in html and "63%" in html and "5.2" in html and "1.16" in html
    assert "2 data gaps" in _text(html)
    assert "cleared of" not in html  # no screen tile in the header


def test_header_missing_numbers_say_data_unavailable() -> None:
    html = rc.review_header_html("2026-12-13", "NEUTRAL", None, None, None, None, 0)
    assert _text(html).count("data unavailable") == 4
    assert "no data gaps" in _text(html)


# --- look-into card --------------------------------------------------------


def test_card_missing_split_and_flow_show_data_unavailable() -> None:
    h = _facts(split=None, flow=_EMPTY_FLOW, rel_accumulation=None)
    text = _text(rc.look_into_card_html(h, _CLUSTER, _CLUSTER.members))
    drives = text.split("What drives it")[1].split("Money flow")[0]
    assert "data unavailable" in drives
    flow = text.split("Money flow")[1].split("Trend and position")[0]
    for label in ("Institutions", "Insiders", "Short interest", "Accumulation"):
        assert label in flow
    # institutions, insiders, short interest, accumulation, put/call, earnings
    assert flow.count("data unavailable") >= 6


def test_card_flow_lines_carry_their_dates() -> None:
    text = _text(rc.look_into_card_html(_facts(), _CLUSTER, _CLUSTER.members))
    assert "Institutions 72% held · top holders ▲ +1.8% (13F as of 2026-09-30)" in text
    assert "Short interest 2.5% of float · change ▲ +10.0% (as of 2026-11-29)" in text
    assert "(as of 2026-12-13)" in text  # insiders / accumulation / put-call date
    assert "2027-01-26" in text  # next earnings


def test_card_sections_cluster_split_trend() -> None:
    text = _text(rc.look_into_card_html(_facts(), _CLUSTER, _CLUSTER.members))
    for section in (
        "Your cluster",
        "What drives it",
        "Money flow",
        "Trend and position",
        "Concentration",
    ):
        assert section in text
    assert "BBB" in text and "0.71" in text and "34%" in text
    assert "Market 30%" in text and "Own 40%" in text
    assert "Above the 200-day line" in text and "+25.0%" in text


def test_singleton_cluster_without_history_says_so() -> None:
    lone = Cluster(1, ("AAA",), None, 0.12)
    text = _text(rc.look_into_card_html(_facts(split=None), lone, lone.members))
    assert "too little" in text.lower()


def test_no_card_contains_action_words() -> None:
    review = _sample()
    by_id = {c.id: c for c in review.clusters}
    for h in review.holdings:
        for conc in ("trim", "stop_adding", "ok"):
            c = by_id.get(h.cluster_id)
            html = rc.look_into_card_html(
                replace(h, concentration=conc), c, c.members if c else ()
            )
            for word in ("TRIM", "REDUCE", "consider trimming"):
                assert word not in html
            assert "trim" not in html.lower()
    for idea in review.ideas:
        html = rc.idea_card_html(idea)
        assert "TRIM" not in html and "REDUCE" not in html


def test_card_escapes_text() -> None:
    html = rc.look_into_card_html(_facts(ticker="<b>X", sector="<i>"), None, ())
    assert "<b>X" not in html and "&lt;b&gt;X" in html


# --- show all ------------------------------------------------------------


def test_show_all_rows_one_per_holding_with_exact_columns() -> None:
    review = _sample()
    rows = rc.show_all_rows(review)
    assert len(rows) == len(review.holdings)
    assert all(
        list(r)
        == [
            "Ticker",
            "Weight",
            "Cluster",
            "Concentration",
            "Trend",
            "Flow",
            "Earnings",
        ]
        for r in rows
    )
    assert all(isinstance(v, str) for r in rows for v in r.values())


def test_show_all_missing_facts_are_data_unavailable() -> None:
    h = _facts(below_trend=None, flow=_EMPTY_FLOW, rel_accumulation=None)
    review = replace(_sample(), holdings=(h,), clusters=(_CLUSTER,))
    (row,) = rc.show_all_rows(review)
    assert row["Trend"] == "data unavailable"
    assert row["Flow"] == "data unavailable"
    assert row["Earnings"] == "data unavailable"
    assert row["Weight"] == "12.0%"


# --- ideas ---------------------------------------------------------------


def test_idea_card_footnote_and_fields() -> None:
    html = rc.idea_card_html(IdeaShell("SPG", 1.18, "Above trend.", 0.35))
    text = _text(html)
    assert "SPG" in text and "Above trend." in text and "0.35" in text
    assert "Paper tracking starts in P2b-2" in text


def test_idea_card_missing_corr_data_unavailable() -> None:
    text = _text(rc.idea_card_html(IdeaShell("SPG", 1.18, "w", None)))
    assert "data unavailable" in text


# --- banner -------------------------------------------------------------


def test_uploaded_book_banner_says_your_book() -> None:
    from adapters.visualization.components.onboarding import render_book_banner_html

    html = render_book_banner_html(is_sample=False, n_holdings=57)
    assert "Your book — 57 holdings · uploaded this session" in html
    assert "Sample book" not in html


def test_sample_banner_keeps_sample_text() -> None:
    from adapters.visualization.components.onboarding import render_book_banner_html

    html = render_book_banner_html(is_sample=True, n_holdings=10)
    assert "Sample book" in html and "Your book" not in html


def test_review_cards_no_forbidden_words() -> None:
    from domain.fit import FORBIDDEN_WORDS

    src = inspect.getsource(rc).lower()
    for w in FORBIDDEN_WORDS:
        assert w not in src, f"forbidden word {w!r} in review_cards.py"


def test_header_notes_brief_date_when_it_differs() -> None:
    html = rc.review_header_html(
        "2026-12-13", "NEUTRAL", 3.2, 0.63, 5.2, 1.16, 0, brief_as_of="2026-07-19"
    )
    assert _text(html).count("(brief as of 2026-07-19)") == 4
    same = rc.review_header_html(
        "2026-12-13", "NEUTRAL", 3.2, 0.63, 5.2, 1.16, 0, brief_as_of="2026-12-13"
    )
    assert "brief as of" not in same


# --- graphics (owner feedback 2026-12-14: cards read as walls of text) -------

_PATH = {
    "trend_closes": tuple(100.0 + i for i in range(30)),
    "trend_sma": tuple(110.0 for _ in range(30)),
}


def test_card_draws_trend_chart_with_labelled_200_day_line() -> None:
    html = rc.look_into_card_html(_facts(**_PATH), _CLUSTER, _CLUSTER.members)
    assert 'data-chart="trend"' in html and "<svg" in html
    assert "200-day" in _text(html)
    assert "<title>" in html  # hover tooltip


def test_card_without_trend_path_has_no_chart_but_keeps_text() -> None:
    html = rc.look_into_card_html(_facts(), _CLUSTER, _CLUSTER.members)
    assert 'data-chart="trend"' not in html
    assert "Above the 200-day line" in _text(html)


def test_driver_bar_segments_sum_to_full_width_with_legend() -> None:
    html = rc.look_into_card_html(_facts(), _CLUSTER, _CLUSTER.members)
    assert 'data-chart="drivers"' in html
    widths = [
        float(w) for w in re.findall(r'data-seg="[a-z]+" style="flex:([\d.]+)', html)
    ]
    assert len(widths) == 5 and abs(sum(widths) - 100.0) < 0.6
    assert "Market 30%" in _text(html) and "Own 40%" in _text(html)


def test_flow_chip_flags_only_when_an_adr070_rule_fires() -> None:
    calm = rc.look_into_card_html(_facts(), _CLUSTER, _CLUSTER.members)
    assert 'data-flag="fired"' not in calm
    sold = _facts(flow=replace(_facts().flow, inst_top_holders_change_pct=-3.0))
    hot = rc.look_into_card_html(sold, _CLUSTER, _CLUSTER.members)
    assert hot.count('data-flag="fired"') == 1
    assert "⚠" in hot  # icon + label, never colour alone


def test_card_header_badges_gain_and_limit_status() -> None:
    text = _text(rc.look_into_card_html(_facts(), _CLUSTER, _CLUSTER.members))
    assert "▲ +25.0%" in text
    assert "Hard limit" in text
    down = _text(
        rc.look_into_card_html(
            _facts(unrealized_pct=-0.1, concentration="ok"), _CLUSTER, _CLUSTER.members
        )
    )
    assert "▼ -10.0%" in down and "Within limits" in down


def test_no_arrow_for_a_change_that_rounds_to_zero() -> None:
    flat = _facts(flow=replace(_facts().flow, eps_revision_30d_pct=-0.04))
    text = _text(rc.look_into_card_html(flat, _CLUSTER, _CLUSTER.members))
    assert "EPS estimates 30d -0.0%" in text and "30d ▼" not in text


def test_gain_badge_neutral_when_it_rounds_to_zero() -> None:
    text = _text(
        rc.look_into_card_html(
            _facts(unrealized_pct=-0.0004), _CLUSTER, _CLUSTER.members
        )
    )
    assert "▼" not in text.split("Trend")[0] and "▲" not in text.split("Trend")[0]


def test_flow_arrows_sit_next_to_the_change_they_describe() -> None:
    text = _text(rc.look_into_card_html(_facts(), _CLUSTER, _CLUSTER.members))
    assert "top holders ▲ +1.8%" in text
    assert "change ▲ +10.0%" in text
    assert "6m net ▼ -12,000" in text


def test_trend_chart_states_its_range() -> None:
    html = rc.look_into_card_html(_facts(**_PATH), _CLUSTER, _CLUSTER.members)
    assert "Range 100.00–129.00" in _text(html)
