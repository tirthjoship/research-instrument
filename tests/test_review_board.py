"""Home board builders: pure HTML over the weekly review, tested on output."""

from __future__ import annotations

import inspect
import json
import re
from dataclasses import replace
from datetime import date
from pathlib import Path

from adapters.visualization.advisor_view import ActOnRow, act_on_rows
from adapters.visualization.components import review_board as rb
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


def _rows(review: WeeklyReview) -> list[ActOnRow]:
    return act_on_rows([dict(r) for r in review.preview_advice], set(), False, {})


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
        concentration="stop_adding",
        stake=0.5,
        rank=1,
        trend_closes=(10.0, 11.0, 12.0, 11.5),
        trend_sma=(10.0, 10.2, 10.5, 10.8),
    )
    return replace(base, **kw)  # type: ignore[arg-type]


def _review(
    *holdings: HoldingFacts, clusters: tuple[Cluster, ...] = ()
) -> WeeklyReview:
    return WeeklyReview(
        as_of="2026-12-14",
        rules_version="research-v1",
        regime="NEUTRAL",
        holdings=holdings,
        clusters=clusters,
        look_into=tuple(h.ticker for h in holdings if h.rank),
        ideas=(),
        preview_advice=(),
        data_gaps=(),
        metrics={},
    )


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def test_header_week_label_regime_and_book() -> None:
    html = rb.board_header_html(_sample(), "Sample book · at close")
    sample_as_of = json.loads(_SAMPLE.read_text())["as_of"]
    assert rb.week_label(sample_as_of) in html
    assert "Regime · Neutral" in _text(html) and "Sample book · at close" in html
    assert rb.week_label("2026-12-14") == "Week of Dec 14, 2026"
    assert rb.week_label("bad") == "Week of bad"


def test_kpis_count_limits_trend_and_biggest_bet() -> None:
    a = _facts(ticker="AAA", concentration="trim", below_trend=True)
    b = _facts(ticker="BBB", concentration="stop_adding", cluster_id=2)
    c = _facts(ticker="CCC", concentration="ok", below_trend=None, cluster_id=2)
    clusters = (Cluster(1, ("AAA",), None, 0.20), Cluster(2, ("BBB", "CCC"), 0.7, 0.30))
    text = _text(rb.kpi_tiles_html(_review(a, b, c, clusters=clusters)))
    assert "Over a limit 2 1 hard · 1 soft" in text
    assert "Below 200-day 1 of 2 holdings" in text  # unknown trend not counted
    assert "Biggest single bet 30% BBB + CCC move together" in text


def test_only_the_hard_limit_tile_alerts() -> None:
    calm = rb.kpi_tiles_html(_review(_facts(concentration="stop_adding")))
    hot = rb.kpi_tiles_html(_review(_facts(concentration="trim")))
    assert "alert" not in calm and hot.count(" alert") == 1


def test_flow_flag_kpi_counts_an_estimates_cut() -> None:
    cut = _facts(flow=replace(_facts().flow, eps_revision_30d_pct=-2.0))
    assert "Flow flags 1" in _text(rb.kpi_tiles_html(_review(cut)))


def test_sector_strip_sums_holdings_by_sector() -> None:
    a = _facts(ticker="AAA", weight=0.30)
    b = _facts(ticker="BBB", weight=0.10, sector="Energy")
    c = _facts(ticker="CCC", weight=0.15)
    got = rb.sector_weights(_review(a, b, c))
    assert [s for s, _ in got] == ["Financials", "Energy"]
    assert [round(w, 6) for _, w in got] == [0.45, 0.10]
    html = rb.sector_strip_html(_review(a, b, c))
    assert "Financials" in html and "45.0%" in html
    assert html.count('data-chart="bullet"') == 2


def test_bullet_colour_tracks_the_limits() -> None:
    assert rb.DOWN in rb.bullet_html(0.25, 0.10, 0.20, "X")
    assert rb.WARN in rb.bullet_html(0.12, 0.10, 0.20, "X")
    calm = rb.bullet_html(0.05, 0.10, 0.20, "X")
    assert rb.DOWN not in calm and rb.WARN not in calm
    assert "soft 10%" in calm and "hard 20%" in calm  # hover names both limits


def test_spark_needs_matching_paths() -> None:
    assert 'data-chart="spark"' in rb.spark_svg((1.0, 2.0), (1.0, 1.5), False)
    assert "data-chart" not in rb.spark_svg((1.0,), (1.0,), False)
    assert "data-chart" not in rb.spark_svg((1.0, 2.0), (1.0,), False)
    assert rb.WARN in rb.spark_svg((2.0, 1.0), (1.5, 1.5), True)


def test_grid_has_every_holding_ranked_first_and_the_act_on_panel() -> None:
    review = _sample()
    html = rb.monitor_board_html(review, _rows(review), "Sample book — nothing logged")
    order = re.findall(r'data-row="([^"]+)"', html)
    assert sorted(order) == sorted(h.ticker for h in review.holdings)
    assert order[: len(review.look_into)] == sorted(
        review.look_into,
        key=lambda t: next(h.rank for h in review.holdings if h.ticker == t),
    )
    assert 'data-panel="act-on"' in html and "Sample book — nothing logged" in html


def test_actions_come_only_from_act_on_rows() -> None:
    """A hard-limit holding names no action unless an Act-on row carries one."""
    h = _facts(concentration="trim")
    review = _review(h)
    bare = rb.monitor_board_html(review, [], "m")
    grid = bare[bare.index('data-grid="holdings"') :]
    assert "trim" not in _text(grid).lower()
    row = ActOnRow(
        "Trim AAA ~2.0 sh in TFSA (≈$900)",
        "why",
        "",
        ("→ VOO in TFSA",),
        False,
        "trim",
        0.40,
        0.20,
        0.35,
        "Financials",
        "AAA",
    )
    html = rb.monitor_board_html(review, [row], "m")
    assert '<span class="chip trim"' in html and ">Trim 2.0 sh<" in html
    panel = _text(rb.act_on_panel_html([row], "m"))
    assert "trim AAA 2.0 sh ≈$900" in panel
    assert "→ VOO in TFSA · Financials 40.0% over 35%" in panel


def test_act_on_panel_folds_stop_adding_into_chips() -> None:
    review = _sample()
    rows = _rows(review)
    html = rb.act_on_panel_html(rows, "m")
    stops = [r for r in rows if r.kind == "stop_adding"]
    assert f"Stop adding · {len(stops)}" in _text(html)
    assert html.count('class="chip stop"') == len(stops)
    assert "Nothing to trim" not in html
    glide = next(r for r in rows if r.kind == "glide")
    step = _text(rb.act_on_panel_html([glide], "m"))
    assert f"{glide.subject}" in step and "could fund Core" in step
    assert "candidate to fund Core while" not in step  # the long sentence is gone
    assert "Nothing to trim or glide" in rb.act_on_panel_html([], "m")


def test_flow_cells_flag_only_when_a_rule_fires() -> None:
    calm = rb.monitor_board_html(_review(_facts()), [], "m")
    assert "Leaving" not in calm and "Steady" in calm
    sold = _facts(rel_accumulation=0.5)
    assert "Leaving" in rb.monitor_board_html(_review(sold), [], "m")


def test_missing_facts_show_a_dash_not_a_flag() -> None:
    bare = _facts(
        below_trend=None,
        unrealized_pct=None,
        rel_accumulation=None,
        flow=FlowFacts(ticker="AAA", facts_as_of=date(2026, 12, 13)),
        trend_closes=(),
        trend_sma=(),
    )
    html = rb.monitor_board_html(_review(bare), [], "m")
    grid = _text(html[html.index('data-grid="holdings"') :])
    for word in ("Below", "Above", "Leaving", "Steady", "Cut"):
        assert word not in grid
    assert grid.count("—") >= 5


def test_sector_only_limit_is_labelled_in_the_grid() -> None:
    small = _facts(ticker="AAA", weight=0.05)
    big = _facts(ticker="BBB", weight=0.20)
    html = rb.monitor_board_html(_review(small, big), [], "m")
    assert "sector 25%" in _text(html)


def test_ideas_table_bars_and_empty_state() -> None:
    ideas = (
        IdeaShell("SPG", 1.2, "SPG: RESEARCH_ONLY. Price is 7.6 ATRs up.", 0.7),
        IdeaShell("X", 0.6, "x", None),
    )
    html = rb.ideas_table_html(ideas)
    assert html.count("data-idea=") == 2 and rb.WARN in html  # high overlap is amber
    assert ">Price is 7.6 ATRs up.<" in html and "SPG: RESEARCH_ONLY" not in html
    assert "No screen ideas" in rb.ideas_table_html(())


def test_detail_shows_signals_limits_drivers_and_group() -> None:
    h = _facts(flow=replace(_facts().flow, inst_top_holders_change_pct=-3.0))
    review = _review(h, _facts(ticker="BBB", rank=None, weight=0.1))
    group = Cluster(1, ("AAA", "BBB"), 0.71, 0.34)
    assert "#1 to research" in _text(rb.detail_header_html(h))
    facts = rb.detail_facts_html(h)
    assert facts.count(
        "data-flag=fired"
    ) == 1 and "Range 10.00–12.00 · above the 200-day" in _text(facts)
    side = _text(rb.detail_side_html(h, review, group, []))
    assert "Moves with BBB · 34% together" in side
    assert "Market 30%" in side and "Own 40%" in side
    assert "Stop adding" in side and "2027-01-26" in side


def test_driver_bar_segments_sum_to_full_width() -> None:
    html = rb.driver_bar_html(VarianceSplit(0.30, 0.20, 0.05, 0.05, 0.40))
    widths = [
        float(w) for w in re.findall(r'data-seg="[a-z]+" style="flex:([\d.]+)', html)
    ]
    assert len(widths) == 5 and abs(sum(widths) - 100.0) < 0.6
    assert "—" in rb.driver_bar_html(None)


def test_trend_figure_has_price_and_200_day() -> None:
    fig = rb.trend_figure(_facts())
    assert fig is not None
    assert [t.name for t in fig.data] == ["200-day", "Price"]
    assert list(fig.data[1].x)[-1] == 0  # the last point is the review week
    assert rb.trend_figure(_facts(trend_closes=(), trend_sma=())) is None


def test_text_is_escaped() -> None:
    h = _facts(ticker="<b>X", sector="<i>")
    html = rb.monitor_board_html(_review(h), [], "m") + rb.detail_header_html(h)
    assert "<b>X" not in html and "&lt;b&gt;X" in html


def test_review_board_no_forbidden_words() -> None:
    from domain.fit import FORBIDDEN_WORDS

    src = inspect.getsource(rb).lower()
    for w in FORBIDDEN_WORDS:
        assert w not in src, f"forbidden word {w!r} in review_board.py"


def test_uploaded_book_banner_says_your_book() -> None:
    from adapters.visualization.components.onboarding import render_book_banner_html

    html = render_book_banner_html(is_sample=False, n_holdings=57)
    assert "Your book — 57 holdings · uploaded this session" in html
    assert "Sample book" not in html


def test_sample_banner_keeps_sample_text() -> None:
    from adapters.visualization.components.onboarding import render_book_banner_html

    html = render_book_banner_html(is_sample=True, n_holdings=10)
    assert "Sample book" in html and "Your book" not in html
