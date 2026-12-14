"""Weekly Brief tab — the decision cockpit. Renders brief_summary.json."""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
import threading
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from time import sleep as _time_sleep
from time import time as _time_time
from typing import Any

import streamlit as st

from adapters.visualization.advisor_view import ActOnRow, ledger_source, resolve_act_on
from adapters.visualization.book_context import (
    SAMPLE_REVIEW_PATH,
    SESSION_BRIEF_PATH_KEY,
    SESSION_HOLDINGS_CSV_KEY,
    SESSION_REPORTS_DIR_KEY,
    SESSION_REVIEW_PATH_KEY,
    SESSION_SAMPLE_REFRESH_BRIEF_KEY,
    SESSION_SAMPLE_REFRESH_REPORTS_KEY,
    SESSION_SAMPLE_REFRESH_REVIEW_KEY,
    UIBookContext,
    resolve_ui_book_context,
)
from adapters.visualization.card_fetch import fetch_card
from adapters.visualization.components.decision_card import _case_html
from adapters.visualization.components.evidence_chip import render_evidence_chip
from adapters.visualization.components.onboarding import render_book_banner_html
from adapters.visualization.components.review_board import (
    BOARD_CSS,
    board_header_html,
    detail_facts_html,
    detail_header_html,
    detail_side_html,
    ideas_table_html,
    kpi_tiles_html,
    monitor_board_html,
    sector_strip_html,
    trend_figure,
)
from adapters.visualization.data_loader import (
    load_brief_summary,
    load_weekly_brief,
    load_weekly_review,
    staleness_days,
)
from adapters.visualization.holdings_syncer import (
    rebuild_weekly_brief_cached,
    rebuild_weekly_review,
)
from adapters.visualization.run_gate import RUN_GATE_HELP, evaluate_run_gate
from adapters.visualization.run_gate import get_last_run_ts as _gate_get_last_run_ts
from adapters.visualization.run_gate import is_processing as _gate_is_processing
from adapters.visualization.run_gate import set_last_run_ts as _gate_set_last_run_ts
from adapters.visualization.run_gate import set_processing as _gate_set_processing
from application.card_loading import select_case_summarizer
from application.case_batch import run_cases_in_batches
from application.case_builder import build_case_context
from application.case_cache import load_cached_case
from application.holdings_reader import read_holdings
from application.personal_case_facts import (
    personal_case_extra_facts,
    personal_case_news,
)
from application.runtime_guard import holdings_upload_enabled
from application.weekly_review_use_case import WeeklyReview
from domain.case_models import CaseContext
from domain.evidence_rag import RagColor
from domain.evidence_registry import EvidenceEntry
from domain.evidence_registry import Verdict as EvidenceVerdict
from domain.evidence_registry import entries_by_verdict


# st.fragment fallback: no-op decorator if the Streamlit version doesn't have it.
def _fragment_noop(*_args: object, **_kwargs: object) -> Callable[[Any], Any]:
    def _wrap(func: Any) -> Any:
        return func

    return _wrap


_fragment: Callable[..., Callable[[Any], Any]] = getattr(st, "fragment", _fragment_noop)

_SUMMARY_PATH = "data/personal/brief_summary.json"
_BRIEF_MD_PATH = "data/personal/weekly_brief.md"
_ADHERENCE_PATH = "data/personal/adherence_log.jsonl"
_REPORTS_DIR = "data/reports"


def _render_onboarding_html(ctx: UIBookContext) -> str:
    """Book banner for the Home tab: the sample's text, or the uploaded count."""
    return render_book_banner_html(ctx.is_sample, len(ctx.book))


def _clear_tab_loading_overlay() -> None:
    """Remove stuck cross-tab loading overlay so Home stays interactive."""
    import streamlit.components.v1 as components

    components.html(
        """<script>
        (function () {
          var doc = window.parent.document;
          var overlay = doc.getElementById("scr-load-overlay");
          if (overlay) overlay.remove();
          delete doc.body.dataset.scrPending;
        })();
        </script>""",
        height=0,
    )


_CASE_PENDING: object = object()  # sentinel: background fetch not done for this ticker


#: seconds between tickers in the background case-fetch worker below. Each
#: ticker fires ~4 yfinance calls (info, prices, price history, earnings) via
#: fetch_card; firing all needs-review tickers back-to-back with zero pacing
#: is what tripped Yahoo's burst rate-limit on the Cloud deploy. Module-level
#: seam so tests can stub it out (no real sleeping).
_CASE_FETCH_PACE_S = 0.6
_SLEEP = _time_sleep


def _launch_case_fetcher(
    cards: list[tuple[str, dict[str, Any]]],
    summarizer: object,
    cases: dict[str, Any],
    reports_dir: str,
) -> None:
    """Start a daemon thread that pre-fetches Gemini case data into `cases` dict.

    The thread runs independently of tab navigation — the user can switch tabs
    while it works.  Results land in `cases` (same object held in session_state)
    so subsequent Home renders use cached data with zero Gemini re-calls.

    ``reports_dir``-scoped cache_path (mirrors Screener/Stock Analysis) —
    ``data/personal/cited_cases.json`` is gitignored and never exists on a
    fresh Cloud clone, so every visitor would otherwise fire a live, uncached
    Gemini call for every needs-review holding on every Home tab load.
    """
    cache_path = f"{reports_dir}/home_cited_cases.json"

    def _worker() -> None:
        pending_contexts: list[CaseContext] = []
        pending_tickers: list[str] = []

        for ticker, h in cards:
            if ticker in cases:
                continue
            try:
                card = fetch_card(ticker)
                cached = load_cached_case(cache_path, ticker)
                if cached is not None:
                    cases[ticker] = cached
                else:
                    news = personal_case_news(ticker)
                    extra_facts = personal_case_extra_facts(
                        ticker,
                        verdict=str(h.get("verdict", "")),
                        why=str(h.get("why", "")),
                    )
                    sigs = tuple(
                        s
                        for s in getattr(card, "signals", ())
                        if s.color is not RagColor.GAP
                    )
                    ctx = build_case_context(ticker, sigs, news)
                    if extra_facts:
                        ctx = replace(ctx, facts=ctx.facts + extra_facts)
                    pending_contexts.append(ctx)
                    pending_tickers.append(ticker)
            except Exception:  # noqa: BLE001
                cases[ticker] = None  # mark attempted; expander shows honest "—"
            # yfinance pacing (fetch_card above) — unrelated to the Gemini
            # batching below, kept as-is: this protects against a separate,
            # already-diagnosed Yahoo burst rate-limit.
            _SLEEP(_CASE_FETCH_PACE_S)

        if pending_contexts:
            try:
                results = run_cases_in_batches(pending_contexts, summarizer)  # type: ignore[arg-type]
                for ticker, result in zip(pending_tickers, results, strict=True):
                    cases[ticker] = result
            except Exception:  # noqa: BLE001
                for ticker in pending_tickers:
                    cases[ticker] = None

    threading.Thread(target=_worker, daemon=True).start()


_HOME_CASES_KEY = "_home_holding_cases"  # dict[ticker -> CaseResult|None]
_HOME_FETCH_STARTED_KEY = "_home_fetch_started"
_HOME_FETCH_LANDED_KEY = "_home_fetch_landed"  # one-shot: already reran on completion
_HOME_BRIEF_PROCESSING_KEY = "home_brief_processing"
_HOME_BRIEF_STARTED_AT_KEY = "home_brief_rebuild_started_at"
_HOME_BRIEF_PROGRESS_PATH_KEY = "home_brief_rebuild_progress_path"
_UPLOAD_KEY_VER = "ob_upload_key_ver"

# tempfile.mkdtemp() has no built-in cleanup — on a long-lived Cloud
# container these session-scoped tmp dirs (holdings CSV + rebuild
# artifacts) would otherwise accumulate on disk indefinitely, one per
# upload / one per "Run brief" click. Each new dir immediately supersedes
# the previous one (session_state pointers only ever reference the
# newest), so the previous dir is safe to delete right before creating
# the new one.
_HOME_UPLOAD_TMP_DIR_KEY = "home_upload_tmp_dir"
_HOME_BRIEF_RUN_TMP_DIR_KEY = "home_brief_run_tmp_dir"


def _replace_tracked_tmp_dir(session_key: str, new_dir: str) -> None:
    """Delete the tmp dir previously tracked under session_key (if any), then
    record new_dir as the current one."""
    old_dir = st.session_state.get(session_key)
    if old_dir:
        shutil.rmtree(old_dir, ignore_errors=True)
    st.session_state[session_key] = new_dir


# run_gate.py state name — shared process-wide (see run_gate.py's module
# docstring) so concurrent visitors can't each trigger their own full-universe
# scan. Distinct from _HOME_BRIEF_PROCESSING_KEY (st.session_state), which
# stays purely for this one session's own "show a spinner, rerun when my
# click's rebuild finishes" UI bookkeeping.
_GATE_NAME = "home_brief"


def _review_failed_marker(progress_path: str) -> str:
    return f"{progress_path}.review_failed"


def _review_rebuild_failed() -> bool:
    """True when this session's latest rebuild could not write the review."""
    progress_path = st.session_state.get(_HOME_BRIEF_PROGRESS_PATH_KEY)
    return bool(progress_path) and os.path.exists(
        _review_failed_marker(str(progress_path))
    )


def _start_dashboard_rebuild_background(
    holdings_csv: str | None = None,
    out_path: str | None = None,
    progress_path: str | None = None,
) -> None:
    """Rebuild brief_summary.json, then weekly_review.json next to it, in a
    daemon thread (non-blocking). The .done marker is written only after both.

    ``holdings_csv``/``out_path`` default to the personal dogfood paths; the
    session-upload path passes a session/temp pair so the rebuild never
    touches ``data/personal/``. ``progress_path``, when given, is the file
    the CLI subprocess writes real per-ticker fetch progress to (see
    _fetch_correlation_signals) — recorded in session_state so
    _render_brief_processing_status can poll it.
    """
    if st.session_state.get(_HOME_BRIEF_PROCESSING_KEY):
        return
    st.session_state[_HOME_BRIEF_PROCESSING_KEY] = True
    st.session_state[_HOME_BRIEF_STARTED_AT_KEY] = _time_time()
    st.session_state[_HOME_BRIEF_PROGRESS_PATH_KEY] = progress_path
    st.session_state.pop("home_brief_rebuild_error", None)
    st.session_state.pop("home_review_rebuild_error", None)
    _gate_set_processing(_GATE_NAME, True)
    if progress_path is not None:
        with contextlib.suppress(OSError):
            os.remove(_review_failed_marker(progress_path))

    brief_md = Path(out_path or "data/personal/weekly_brief.md")
    brief_summary = str(brief_md.with_name("brief_summary.json"))
    review_out = str(brief_md.with_name("weekly_review.json"))

    def _worker() -> None:
        try:
            rebuild_weekly_brief_cached(
                holdings_csv=holdings_csv,
                out_path=out_path,
                progress_path=progress_path,
            )
        except Exception:  # noqa: BLE001
            st.session_state["home_brief_rebuild_error"] = True
        else:
            # A failed review must not mark the (good) brief as failed.
            try:
                rebuild_weekly_review(holdings_csv, brief_summary, review_out)
            except Exception:  # noqa: BLE001
                # session_state from a thread is unreliable; the marker file
                # is what Home reads (see _review_rebuild_failed).
                st.session_state["home_review_rebuild_error"] = True
                if progress_path is not None:
                    with contextlib.suppress(OSError):
                        Path(_review_failed_marker(progress_path)).write_text("1")
        finally:
            # Best-effort — a background thread's st.session_state write has
            # no ScriptRunContext and is not reliably observed by the polling
            # fragment (this was the stuck-banner bug). The .done marker file
            # below is the reliable channel: plain filesystem I/O needs no
            # Streamlit context, mirroring the progress_path pattern already
            # used for per-ticker fetch progress.
            st.session_state[_HOME_BRIEF_PROCESSING_KEY] = False
            st.session_state["home_brief_rebuild_done"] = True
            _gate_set_processing(_GATE_NAME, False)
            if progress_path is not None:
                with contextlib.suppress(OSError):
                    Path(f"{progress_path}.done").write_text("1")

    threading.Thread(target=_worker, daemon=True).start()


_HOME_LAST_BRIEF_RUN_KEY = "home_brief_last_run_ts"


def _trigger_brief_run(ctx: UIBookContext) -> None:
    """Kick off a background brief rebuild for the resolved context.

    Sample book: reads the committed sample CSV but writes into a fresh
    session-scoped temp dir — never overwrites data/sample/brief_summary.json.
    Uploaded book: rebuilds from its session holdings CSV into a fresh temp
    dir too, so each Run click never collides with an earlier one.
    """
    import time as _time  # noqa: PLC0415

    now = _time.time()
    st.session_state[_HOME_LAST_BRIEF_RUN_KEY] = now
    _gate_set_last_run_ts(_GATE_NAME, now)
    tmp_dir = tempfile.mkdtemp(prefix="stockrec_brief_run_")
    _replace_tracked_tmp_dir(_HOME_BRIEF_RUN_TMP_DIR_KEY, tmp_dir)
    out_path = str(Path(tmp_dir) / "weekly_brief.md")
    brief_path = str(Path(tmp_dir) / "brief_summary.json")
    review_path = str(Path(tmp_dir) / "weekly_review.json")
    progress_path = str(Path(tmp_dir) / "rebuild_progress.json")

    if ctx.is_sample:
        st.session_state[SESSION_SAMPLE_REFRESH_BRIEF_KEY] = brief_path
        st.session_state[SESSION_SAMPLE_REFRESH_REPORTS_KEY] = _REPORTS_DIR
        st.session_state[SESSION_SAMPLE_REFRESH_REVIEW_KEY] = review_path
        _start_dashboard_rebuild_background(
            holdings_csv="data/sample/sample_book.csv",
            out_path=out_path,
            progress_path=progress_path,
        )
    else:
        holdings_csv = st.session_state.get(SESSION_HOLDINGS_CSV_KEY)
        st.session_state[SESSION_BRIEF_PATH_KEY] = brief_path
        st.session_state[SESSION_REPORTS_DIR_KEY] = _REPORTS_DIR
        st.session_state[SESSION_REVIEW_PATH_KEY] = review_path
        _start_dashboard_rebuild_background(
            holdings_csv=holdings_csv,
            out_path=out_path,
            progress_path=progress_path,
        )


def _render_run_brief_gate(ctx: UIBookContext, days: int | None) -> None:
    """Status caption + gated Run button for the weekly brief."""
    age_label = (
        f"{days} day{'s' if days != 1 else ''} old"
        if days is not None
        else "no brief yet"
    )
    gate = evaluate_run_gate(
        staleness_days=days,
        is_running=_gate_is_processing(_GATE_NAME),
        last_run_ts=_gate_get_last_run_ts(_GATE_NAME),
    )
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        st.caption(f"Weekly brief — {age_label}")
        clicked = st.button(
            "↻ Run brief",
            key="home_run_brief",
            disabled=not gate.can_run,
            help=RUN_GATE_HELP[gate.reason],
        )
    if clicked:
        _trigger_brief_run(ctx)
        st.rerun()


def _read_rebuild_progress(progress_path: str) -> dict[str, Any] | None:
    """Read the CLI subprocess's ticker-fetch progress file, if present.

    Returns None on any failure (file doesn't exist yet, still being
    written, malformed JSON) — never raises. The file is written by
    application/cli/brief_commands.py::_fetch_correlation_signals after
    every ticker; a torn read (mid-write) is expected and just means "no
    real progress to show yet," not an error.
    """
    import json  # noqa: PLC0415

    try:
        with open(progress_path) as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None
        return data
    except Exception:  # noqa: BLE001
        return None


def _render_brief_processing_status() -> None:
    """Show real fetch progress (or elapsed time as fallback) while a
    background rebuild is running.

    The rebuild (correlation-graph pacing + holdings-risk + macro-beta) can
    take up to ~90s worst case — a static banner looks frozen for that long.
    Prefers real per-ticker progress (succeeded/failed counts) read from the
    CLI subprocess's progress file when available; falls back to elapsed
    seconds otherwise. Both are real, observed data — never a fabricated
    percentage, matching this project's honesty-first design (never fake a
    series).
    """
    if not st.session_state.get(_HOME_BRIEF_PROCESSING_KEY):
        return
    started_at = st.session_state.get(_HOME_BRIEF_STARTED_AT_KEY)
    elapsed = int(_time_time() - started_at) if started_at is not None else 0

    progress_path = st.session_state.get(_HOME_BRIEF_PROGRESS_PATH_KEY)
    progress = _read_rebuild_progress(progress_path) if progress_path else None

    if progress is not None:
        completed = progress.get("completed", 0)
        total = progress.get("total", 0)
        failed = progress.get("failed", 0)
        failed_note = f", {failed} failed" if failed else ""
        st.info(
            f"⟳ Processing your uploaded holdings — fetching tickers "
            f"{completed}/{total}{failed_note} ({elapsed}s elapsed)…",
            icon="ℹ️",
        )
        return

    st.info(
        f"⟳ Processing your uploaded holdings — {elapsed}s elapsed, "
        "fetching tickers and rebuilding metrics…",
        icon="ℹ️",
    )


_render_brief_processing_status_fragment: Any = _fragment(
    run_every=timedelta(seconds=1)
)(_render_brief_processing_status)


@_fragment(run_every=timedelta(seconds=2))
def _poll_dashboard_rebuild() -> None:
    """Rerun Home when background brief rebuild finishes.

    Checks the {progress_path}.done marker file FIRST — the reliable channel
    (plain filesystem I/O, no Streamlit context needed) — before falling back
    to the best-effort session_state flag, which can get stuck True forever
    if the background thread's write races the polling fragment's read (see
    _start_dashboard_rebuild_background's _worker for the write side).
    """
    progress_path = st.session_state.get(_HOME_BRIEF_PROGRESS_PATH_KEY)
    done_marker = f"{progress_path}.done" if progress_path else None
    marker_done = done_marker is not None and os.path.exists(done_marker)

    if not marker_done and st.session_state.get(_HOME_BRIEF_PROCESSING_KEY):
        return

    session_done = st.session_state.pop("home_brief_rebuild_done", None)
    if marker_done or session_done:
        st.session_state[_HOME_BRIEF_PROCESSING_KEY] = False
        if done_marker:
            with contextlib.suppress(OSError):
                os.remove(done_marker)
        st.session_state.pop(_HOME_CASES_KEY, None)
        st.session_state[_HOME_FETCH_STARTED_KEY] = False
        st.session_state[_HOME_FETCH_LANDED_KEY] = False
        st.rerun()


def _ensure_evidence_fetch_started(
    cards: list[tuple[str, dict[str, Any]]],
    summarizer: object,
    cases: dict[str, Any],
    reports_dir: str,
) -> None:
    """Kick off the background evidence fetch automatically, once per session."""
    if st.session_state.get(_HOME_FETCH_STARTED_KEY, False):
        return
    st.session_state[_HOME_FETCH_STARTED_KEY] = True
    _launch_case_fetcher(cards, summarizer, cases, reports_dir)


def _render_case_fetch_status(cards: list[tuple[str, dict[str, Any]]]) -> None:
    """Single status region for the Look-into cited-case fetch.

    One live progress bar while fetching; auto-lands on "Evidence ready" with
    exactly one full rerun once every ticker is done (so the case expanders,
    rendered outside this fragment's scope, pick up the finished ``cases``
    dict) — no Fetch/Refresh button, ever.

    This is the inner implementation; production callers must use
    ``_render_case_fetch_status_fragment`` so the status region gets its own
    ``st.fragment`` polling cycle.
    """
    cases: dict[str, Any] = st.session_state.get(_HOME_CASES_KEY, {})
    total = len(cards)
    done = sum(1 for ticker, _ in cards if ticker in cases)

    if done < total:
        st.progress(
            done / total, text=f"Fetching evidence — {done} / {total} holdings…"
        )
        return

    if not st.session_state.get(_HOME_FETCH_LANDED_KEY, False):
        st.session_state[_HOME_FETCH_LANDED_KEY] = True
        st.rerun()
        return

    st.success(f"Evidence ready for {total} holdings.", icon="✅")


_render_case_fetch_status_fragment: Any = _fragment(run_every=timedelta(seconds=2))(
    _render_case_fetch_status
)

_LOOK_INTO_CASE_TITLE = "The case — Google AI, from cited sources"


def _look_into_case_cards(review: WeeklyReview) -> list[tuple[str, dict[str, Any]]]:
    """(ticker, context) pairs for the cited-case fetch: the Look-into names only."""
    return [
        (
            t,
            {
                "ticker": t,
                "verdict": "LOOK_INTO",
                "why": f"Number {n} on this week's look-into list.",
            },
        )
        for n, t in enumerate(review.look_into, start=1)
    ]


def _start_look_into_case_fetch(
    review: WeeklyReview, reports_dir: str
) -> list[tuple[str, dict[str, Any]]]:
    """Start the background cited-case fetch for the Look-into tickers, once."""
    cards = _look_into_case_cards(review)
    if not cards:
        return cards
    if _HOME_CASES_KEY not in st.session_state:
        st.session_state[_HOME_CASES_KEY] = {}
        st.session_state[_HOME_FETCH_STARTED_KEY] = False
        st.session_state[_HOME_FETCH_LANDED_KEY] = False
    cases: dict[str, Any] = st.session_state[_HOME_CASES_KEY]
    _ensure_evidence_fetch_started(cards, select_case_summarizer(), cases, reports_dir)
    return cards


def _grid_order(review: WeeklyReview) -> list[Any]:
    """Ranked look-into holdings first, then the rest by weight (as the grid)."""
    return sorted(review.holdings, key=lambda h: (h.rank or 99, -h.weight))


def _render_case(ticker: str) -> None:
    cases: dict[str, Any] = st.session_state.get(_HOME_CASES_KEY, {})
    with st.expander(_LOOK_INTO_CASE_TITLE):
        case = cases.get(ticker, _CASE_PENDING)
        if case is _CASE_PENDING:
            st.caption("⟳ Case loading in the background — it appears here when ready.")
        else:
            st.markdown(_case_html(case), unsafe_allow_html=True)


def _render_detail(
    review: WeeklyReview, rows: list[ActOnRow], reports_dir: str
) -> None:
    """One holding in depth: chart, money flow, limits, drivers, its case."""
    n = len(review.look_into)
    st.markdown(
        f'<div class="ri-sec">LOOK INTO — {n} TO RESEARCH THIS WEEK · '
        f"PICK ANY HOLDING</div>",
        unsafe_allow_html=True,
    )
    order = _grid_order(review)
    if not order:
        st.caption("No holdings in this review.")
        return
    if n:
        cards = _start_look_into_case_fetch(review, reports_dir)
        _render_case_fetch_status_fragment(cards)
    ranks = {h.ticker: h.rank for h in order}
    default = review.look_into[0] if review.look_into else order[0].ticker
    pick = st.segmented_control(
        "Holding",
        options=[h.ticker for h in order],
        default=default,
        format_func=lambda t: f"#{ranks[t]} {t}" if ranks.get(t) else t,
        key="home_detail_pick",
        label_visibility="collapsed",
    )
    ticker = pick or default
    h = next(x for x in order if x.ticker == ticker)
    group = next((c for c in review.clusters if c.id == h.cluster_id), None)
    with st.container(border=True):
        st.markdown(detail_header_html(h), unsafe_allow_html=True)
        left, right = st.columns([1.55, 1], gap="large")
        with left:
            fig = trend_figure(h)
            if fig is not None:
                st.plotly_chart(
                    fig,
                    width="stretch",
                    config={"displayModeBar": False},
                    key=f"home_trend_{h.ticker}",
                )
            st.markdown(detail_facts_html(h), unsafe_allow_html=True)
        with right:
            st.markdown(
                detail_side_html(h, review, group, rows), unsafe_allow_html=True
            )
        if h.ticker in review.look_into:
            _render_case(h.ticker)


def _ideas_caption(summary: dict[str, Any]) -> str:
    """Name the screen the ideas actually came from: the brief summary's own
    candidates, screened at the brief's as_of."""
    base = "Ideas from the weekly brief's screen"
    as_of = str(summary.get("as_of") or "")
    if not as_of:
        return base
    label = str(summary.get("screen_label") or "")
    return f"{base}, run {as_of}" + (f" (label {label})" if label else "")


def _render_ideas(review: WeeklyReview, summary: dict[str, Any]) -> None:
    st.markdown(
        '<div class="ri-sec">IDEAS — FROM THE SCREEN, NOT YET TRACKED</div>',
        unsafe_allow_html=True,
    )
    st.caption(_ideas_caption(summary))
    st.markdown(ideas_table_html(review.ideas), unsafe_allow_html=True)


def _render_board(
    ctx: UIBookContext,
    summary: dict[str, Any],
    review: WeeklyReview,
    reports_dir: str,
) -> None:
    """Header, KPI tiles, sector strip, the grid beside Act on, then detail."""
    label = "Sample book · at close" if ctx.is_sample else "Your book · at close"
    st.markdown(
        BOARD_CSS
        + board_header_html(review, label)
        + kpi_tiles_html(review)
        + sector_strip_html(review),
        unsafe_allow_html=True,
    )
    local, token = (None, None) if ctx.is_sample else ledger_source()
    rows, mode = resolve_act_on(
        ctx.is_sample, review, local, token, date.today().isoformat()[:7]
    )
    st.markdown(monitor_board_html(review, rows, mode), unsafe_allow_html=True)
    _render_detail(review, rows, reports_dir)
    _render_ideas(review, summary)


def _evidence_record_row_html(
    title: str, blurb: str, entries: Sequence[EvidenceEntry]
) -> str:
    """One row of the credibility panel: a heading + the entries as evidence chips.

    *title* and *blurb* are trusted in-house literals; *entries* come straight from
    the evidence registry and are rendered through the shared evidence-chip component
    (so each carries its own meaning / band / ADR / caveat on hover).
    """
    if entries:
        chips = "".join(render_evidence_chip(e, compact=True) for e in entries)
    else:
        chips = '<span style="font-size:12px;color:#94a8ad">— none —</span>'
    return (
        f'<div style="padding:9px 0;border-top:1px solid #eef2f3">'
        f"<div style=\"font-family:'IBM Plex Mono';font-size:10px;text-transform:uppercase;"
        f'letter-spacing:.04em;color:#5b7178">{title}</div>'
        f'<div style="font-size:12px;color:#5b7178;margin:2px 0 6px">{blurb}</div>'
        f'<div style="display:flex;flex-wrap:wrap;gap:6px">{chips}</div>'
        f"</div>"
    )


def _render_evidence_record_html(
    *,
    known: Sequence[EvidenceEntry],
    unproven: Sequence[EvidenceEntry],
    killed: Sequence[EvidenceEntry],
    testing: Sequence[EvidenceEntry],
) -> str:
    """The 'What we know / don't know / still testing' credibility panel.

    A living view of the research record: every product metric, grouped by how much
    trust it has earned. Pure HTML builder — drive it from
    :func:`domain.evidence_registry.entries_by_verdict`. Descriptive only.
    """
    rows = (
        _evidence_record_row_html(
            "What we know",
            "Facts about today, and gates already cleared.",
            known,
        )
        + _evidence_record_row_html(
            "Don't know yet — still researching",
            "Surfaced for research; no measured edge demonstrated.",
            unproven,
        )
        + _evidence_record_row_html(
            "Killed in testing",
            "Tested against a pre-registered gate and discarded.",
            killed,
        )
        + _evidence_record_row_html(
            "Still testing — live gate",
            "Pre-registered, thresholds locked, verdict not yet in.",
            testing,
        )
    )
    return (
        f'<div class="ws-card" style="padding:12px 16px;margin-top:12px">'
        f'<div style="font-family:Fraunces,serif;font-weight:800;font-size:14px;'
        f'margin-bottom:2px">What we know &middot; don&rsquo;t know &middot; '
        f"still testing</div>"
        f'<div style="font-size:12px;color:#5b7178;margin-bottom:2px">'
        f"Every number on this page, graded by how much it has earned. "
        f"Hover any chip for its meaning, healthy band, ADR and caveat. "
        f"Descriptive only.</div>"
        f"{rows}</div>"
    )


def _home_evidence_record_html() -> str:
    """Assemble the credibility panel from the live evidence registry."""
    return _render_evidence_record_html(
        known=(
            entries_by_verdict(EvidenceVerdict.VALIDATED)
            + entries_by_verdict(EvidenceVerdict.DESCRIPTIVE)
        ),
        unproven=(
            entries_by_verdict(EvidenceVerdict.RESEARCH_ONLY)
            + entries_by_verdict(EvidenceVerdict.INCONCLUSIVE)
        ),
        killed=entries_by_verdict(EvidenceVerdict.FALSIFIED),
        testing=entries_by_verdict(EvidenceVerdict.FORWARD_PENDING),
    )


def _stage_csv_upload(uploaded: Any) -> None:
    """Parse an uploaded CSV into the session book (session-only — never
    written to data/personal/), then kick off a background brief rebuild into
    a session-scoped temp directory."""
    try:
        content = uploaded.getvalue().decode("utf-8")
        holdings = read_holdings_from_string(content)
        if not holdings:
            st.error(
                "No valid holdings found. Columns: symbol, quantity, "
                "book value (cad), exchange, account type."
            )
            return

        tmp_dir = tempfile.mkdtemp(prefix="stockrec_session_")
        _replace_tracked_tmp_dir(_HOME_UPLOAD_TMP_DIR_KEY, tmp_dir)
        session_csv = Path(tmp_dir) / "holdings.csv"
        session_csv.write_text(content, encoding="utf-8")
        session_out = Path(tmp_dir) / "weekly_brief.md"

        st.session_state["book"] = holdings
        st.session_state["is_sample_book"] = False
        st.session_state[SESSION_BRIEF_PATH_KEY] = str(
            Path(tmp_dir) / "brief_summary.json"
        )
        # Reset the review path too: a previous upload's Run click pinned it
        # to that book's run dir, and book_context prefers the session key.
        st.session_state[SESSION_REVIEW_PATH_KEY] = str(
            Path(tmp_dir) / "weekly_review.json"
        )
        st.session_state[SESSION_REPORTS_DIR_KEY] = _REPORTS_DIR
        st.session_state[SESSION_HOLDINGS_CSV_KEY] = str(session_csv)
        st.session_state.pop(_HOME_CASES_KEY, None)
        st.session_state[_HOME_FETCH_STARTED_KEY] = False
        st.session_state[_HOME_FETCH_LANDED_KEY] = False
        st.session_state[_UPLOAD_KEY_VER] = (
            int(st.session_state.get(_UPLOAD_KEY_VER, 0)) + 1
        )
        _start_dashboard_rebuild_background(
            holdings_csv=str(session_csv),
            out_path=str(session_out),
            progress_path=str(Path(tmp_dir) / "rebuild_progress.json"),
        )
        st.toast(f"Processing {len(holdings)} holdings from {uploaded.name}")
        st.rerun()
    except Exception as exc:  # noqa: BLE001
        st.error(f"Could not parse or sync CSV: {exc}")


def read_holdings_from_string(content: str) -> list[Any]:
    """Parse holdings CSV text via a temp file (read_holdings expects a path)."""
    import tempfile  # noqa: PLC0415

    with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as tmp:
        tmp.write(content)
        tmp_path = tmp.name
    return read_holdings(tmp_path)


def _handle_onboarding() -> None:
    """Load the book via the resolver (session upload, else sample); show
    sample banner + inline upload CTA. Never auto-reads data/personal/ — that
    stays a CLI-only dogfood path, outside the public UI."""
    ctx = resolve_ui_book_context()
    if "book" not in st.session_state:
        st.session_state["book"] = ctx.book
        st.session_state["is_sample_book"] = ctx.is_sample

        st.session_state.pop(_HOME_CASES_KEY, None)
        st.session_state.pop(_HOME_FETCH_STARTED_KEY, None)
        st.session_state.pop(_HOME_FETCH_LANDED_KEY, None)

    ver = int(st.session_state.get(_UPLOAD_KEY_VER, 0))
    upload_key = f"ob_csv_uploader_{ver}"

    with st.container(horizontal=True, vertical_alignment="center", gap="medium"):
        st.markdown(_render_onboarding_html(ctx), unsafe_allow_html=True)
        if holdings_upload_enabled():
            uploaded = st.file_uploader(
                "Upload your holdings",
                type=["csv"],
                key=upload_key,
                label_visibility="collapsed",
            )
            if uploaded is not None:
                file_sig = f"{uploaded.name}:{getattr(uploaded, 'size', 0)}"
                if st.session_state.get("_ob_last_csv_sig") != file_sig:
                    st.session_state["_ob_last_csv_sig"] = file_sig
                    _stage_csv_upload(uploaded)


def render(
    path: str | None = None,
    adherence_path: str = _ADHERENCE_PATH,
    reports_dir: str | None = None,
    review_path: str | None = None,
) -> None:
    """Home: the weekly review — Act on, Look into, Ideas, then show all."""
    # Landing door — always rendered so the upload stays reachable.
    _handle_onboarding()
    _clear_tab_loading_overlay()
    _poll_dashboard_rebuild()

    # Explicit path/reports_dir (tests, or a future personal CLI-driven view)
    # win; production's no-arg call resolves through the book-context resolver.
    # The review always sits next to its brief.
    ctx = resolve_ui_book_context()
    if review_path is None:
        review_path = (
            str(Path(path).with_name("weekly_review.json"))
            if path is not None
            else ctx.review_path
        )
    path = path if path is not None else ctx.brief_path
    reports_dir = reports_dir if reports_dir is not None else ctx.reports_dir

    summary = load_brief_summary(path)
    review = load_weekly_review(review_path)
    review_failed = _review_rebuild_failed()
    if review is None and review_failed and ctx.is_sample:
        review = load_weekly_review(SAMPLE_REVIEW_PATH)

    if st.session_state.get(_HOME_BRIEF_PROCESSING_KEY):
        _render_brief_processing_status_fragment()
    elif st.session_state.get("home_brief_rebuild_error"):
        st.error(
            "Dashboard rebuild failed. Check terminal logs or run "
            "`python -m application.cli weekly-brief --holdings data/personal/holdings.csv`."
        )

    if summary is None and "book" not in st.session_state:
        st.warning(
            "No structured brief found. Run "
            "`python -m application.cli weekly-brief` to generate it "
            "(stays on your machine)."
        )
        return

    if summary is None:
        # Session book present but no brief_summary.json — offer an honest
        # Run CTA rather than a dead end.
        st.info("Book loaded from session. Run weekly-brief to see Front-Desk vitals.")
        _render_run_brief_gate(ctx, None)
        return

    days = staleness_days(summary.get("as_of", ""))
    # Ruling R11: the committed sample is a fixed snapshot, not a stale book;
    # the board header carries its date.
    if not ctx.is_sample and days is not None and days > 8:
        st.error(
            f"Brief is {days} days old — run "
            "`python -m application.cli weekly-brief` for a fresh one."
        )
    _render_run_brief_gate(ctx, days)

    if review_failed:
        st.warning(
            "The weekly review couldn't be rebuilt — showing the last one."
            if review is not None
            else "The weekly review couldn't be rebuilt."
        )

    if review is None:
        st.info(
            "Building this week's review…"
            if st.session_state.get(_HOME_BRIEF_PROCESSING_KEY)
            else "No weekly review yet — click ↻ Run brief above to build this "
            "week's Act on, Look into and Ideas."
        )
    else:
        _render_board(ctx, summary, review, reports_dir)

    # Credibility panel: reference material after the review, collapsed.
    with st.expander("What we know · don't know · still testing"):
        st.markdown(_home_evidence_record_html(), unsafe_allow_html=True)

    md = load_weekly_brief(path.replace("brief_summary.json", "weekly_brief.md"))
    if md:
        st.download_button(
            "⬇ Download full weekly brief (.md)", md, file_name="weekly_brief.md"
        )
