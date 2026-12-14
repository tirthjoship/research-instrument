"""Weekly Brief tab — the decision cockpit. Renders brief_summary.json."""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
import threading
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from time import sleep as _time_sleep
from time import time as _time_time
from typing import Any

import streamlit as st

from adapters.visualization.advisor_view import render_advisor_from_environment
from adapters.visualization.book_context import (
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
from adapters.visualization.card_fetch import (
    _home_evidence_card,
    fetch_card,
    get_case_on_expand,
    implied_cost,
    window_returns,
)
from adapters.visualization.components.decision_card import (
    render_collapsed_row,
    render_expanded_card,
    render_verdict_rubric_block,
)
from adapters.visualization.components.evidence_chip import (
    render_evidence_chip,
    render_evidence_chip_by_key,
)
from adapters.visualization.components.expandable_row import render_toggle_row
from adapters.visualization.components.formatters import status_pill_html
from adapters.visualization.components.onboarding import render_sample_banner_html
from adapters.visualization.components.proof_tile import render_tile
from adapters.visualization.components.tooltip import tooltip
from adapters.visualization.data_loader import (
    load_brief_summary,
    load_latest_screen,
    load_weekly_brief,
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
from domain.case_models import CaseContext
from domain.discipline import Verdict
from domain.evidence_rag import RagColor
from domain.evidence_registry import EvidenceEntry
from domain.evidence_registry import Verdict as EvidenceVerdict
from domain.evidence_registry import entries_by_verdict
from domain.risk_rubric import classify_net_beta, classify_systematic_share
from domain.screen_diagnostics import ScreenDiagnostics, ScreenVerdict, classify_screen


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
_SCREEN_COVERAGE_FLOOR = 0.5  # mirrors research_candidates.py


def _render_onboarding_html() -> str:
    """Return compact sample-book banner HTML for the Home tab."""
    return render_sample_banner_html()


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


def _parse_screen_diagnostics(
    screen: dict[str, Any] | None,
) -> ScreenDiagnostics | None:
    """Parse ScreenDiagnostics from a screen JSON dict.

    Mirrors the same defensive parsing used in research_candidates.py.
    Returns None when diagnostics are absent or malformed.
    """
    if screen is None:
        return None
    raw_diag = screen.get("diagnostics")
    if not isinstance(raw_diag, dict):
        return None
    try:
        return ScreenDiagnostics(
            scanned=int(raw_diag["scanned"]),
            had_history=int(raw_diag["had_history"]),
            above_trend=int(raw_diag["above_trend"]),
            cleared=int(raw_diag["cleared"]),
        )
    except (KeyError, ValueError, TypeError):
        return None


def _screen_tile_content(
    screen: dict[str, Any] | None,
) -> tuple[str, str | None, str, str]:
    """Derive honest (number, stamp, tone, sub) for the screen evidence tile.

    Rules:
    - HAS_CANDIDATES  → "{cleared} cleared / {scanned}" · no stamp · muted
    - UNDER_POWERED   → "screen under-powered" · no stamp · muted
    - EARNED_ABSTENTION → "{scanned} scanned / 0 cleared" · no stamp · muted
    - No diagnostics (old JSON) → "screen: re-run" · no stamp · muted
    - No screen file → "—" · no stamp · muted

    The =EMH / ABSTAINED stamp is NEVER applied here — it belongs only on the
    return-model falsification tiles (directional accuracy, Rank-IC).
    """
    if screen is None:
        return "—", None, "muted", "No screen file found (DATA GAP)."

    diag = _parse_screen_diagnostics(screen)

    if diag is None:
        # Old cached JSON without diagnostics: neutral, no verdict claim
        return (
            "screen: re-run",
            None,
            "muted",
            "Screen diagnostics unavailable — re-run screen-candidates for a full readout.",
        )

    verdict = classify_screen(diag, _SCREEN_COVERAGE_FLOOR)

    if verdict == ScreenVerdict.HAS_CANDIDATES:
        return (
            f"{diag.cleared} cleared / {diag.scanned}",
            None,
            "muted",
            f"{diag.cleared} name(s) cleared every gate this week.",
        )
    if verdict == ScreenVerdict.UNDER_POWERED:
        return (
            "screen under-powered",
            None,
            "muted",
            f"Only {diag.had_history} of {diag.scanned} had usable price history.",
        )
    # EARNED_ABSTENTION: all names scored, none cleared the bar
    return (
        f"{diag.scanned} scanned / 0 cleared",
        None,
        "muted",
        "All names scored — none cleared the evidence bar this week.",
    )


def _gauge(share: float) -> Any:
    import plotly.graph_objects as go

    fig = go.Figure(
        go.Indicator(
            mode="gauge+number",
            value=share * 100,
            number={"suffix": "%", "font": {"size": 22}},
            gauge={
                "axis": {"range": [0, 100], "visible": False},
                "bar": {"color": "#1D4ED8"},
                "threshold": {
                    "line": {"color": "#B91C1C", "width": 2},
                    "thickness": 0.9,
                    "value": 60,
                },
            },
        )
    )
    fig.update_layout(
        height=120,
        margin={"l": 8, "r": 8, "t": 8, "b": 8},
        paper_bgcolor="rgba(0,0,0,0)",
    )
    return fig


_NEEDS_REVIEW: set[str] = {"REDUCE", "TRIM", "REVIEW"}
_CASE_PENDING: object = (
    object()
)  # sentinel: background thread not yet done for this ticker


def _render_book_strip_html(
    *,
    need_review: int,
    total: int,
    vs_market: float | None,
    net_beta: float | None,
    regime: str,
    screen_cleared: int,
    screen_universe: int,
) -> str:
    t_review = render_tile(
        label=render_evidence_chip_by_key("need_review", compact=True),
        number=f"{need_review} / {total}",
        tone="crimson" if need_review else "muted",
        sub="holdings a rule fired on",
    )
    vm = "—" if vs_market is None else f"{vs_market:+.1f}%"
    t_vm = render_tile(
        label=render_evidence_chip_by_key("vs_market_1y", compact=True),
        number=vm,
        tone="muted",
        sub="realized, vs SPY",
    )
    nb_label = render_evidence_chip_by_key("net_beta", compact=True)
    if net_beta is None:
        t_nb = render_tile(
            label=nb_label, number="—", tone="muted", sub="no macro data"
        )
    else:
        band = classify_net_beta(net_beta).value
        t_nb = render_tile(
            label=nb_label,
            number=f"{net_beta:.2f}",
            stamp=band.upper(),
            tone="muted",
            sub=f"moves ~{net_beta:.2f}x the market",
        )
    t_scr = render_tile(
        label=render_evidence_chip_by_key("screen_cleared", compact=True),
        number=str(screen_cleared),
        tone="green" if screen_cleared else "muted",
        sub=f"cleared of {screen_universe}",
    )
    regime_badge = (
        f"<span style=\"font-family:'IBM Plex Mono';font-size:10px;text-transform:uppercase;"
        f'color:#0F6E80;background:#e6f1f3;border-radius:6px;padding:2px 7px;margin-left:8px">'
        f"{regime}</span>"
    )
    return (
        f"<div>"
        f'<div style="display:flex;align-items:center;margin-bottom:8px">'
        f"<span style=\"font-family:'IBM Plex Mono';font-size:10px;text-transform:uppercase;color:#94a8ad\">Macro regime</span>"
        f"{regime_badge}</div>"
        f'<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:12px">'
        f"{t_review}{t_vm}{t_nb}{t_scr}</div></div>"
    )


def _render_book_health_html(systematic_share: float) -> str:
    pct = round(systematic_share * 100)
    band = classify_systematic_share(systematic_share).value  # e.g. "Macro-leaning"
    flag = (
        '<span style="color:#C9810E">&#x2691; above the 60% flag</span>'
        if systematic_share >= 0.60
        else ""
    )
    ring = (
        f'<div style="width:54px;height:54px;border-radius:50%;flex-shrink:0;'
        f"background:conic-gradient(#0F6E80 {pct}%, #eef2f3 0);display:flex;"
        f'align-items:center;justify-content:center">'
        f'<div style="width:40px;height:40px;border-radius:50%;background:#fff;display:flex;'
        f"align-items:center;justify-content:center;font-family:Fraunces,serif;"
        f'font-weight:800;font-size:13px">{pct}%</div></div>'
    )
    return (
        f'<div style="display:flex;align-items:center;gap:14px;background:#fff;'
        f'border:1px solid #dde7e9;border-radius:12px;padding:12px 15px;margin-top:12px">'
        f"{ring}"
        f"<div><div style=\"font-family:'IBM Plex Mono';font-size:10px;"
        f'text-transform:uppercase;color:#94a8ad">'
        f"Book health &mdash; "
        f'{render_evidence_chip_by_key("systematic_share", compact=True)}</div>'
        f'<div style="font-size:13px;margin-top:3px"><b>{pct}% {band.lower()}</b> &middot; {flag} &mdash; '
        f"adding another same-direction name won't diversify.</div></div></div>"
    )


def _needs_review_cards(
    holdings: list[dict[str, Any]],
) -> list[tuple[str, dict[str, Any]]]:
    """Return (ticker, holding) pairs for holdings that need review."""
    return [(h["ticker"], h) for h in holdings if h.get("verdict") in _NEEDS_REVIEW]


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


def _render_one_holding(
    ticker: str,
    h: dict[str, Any],
    summarizer: object,
    cached_case: object = _CASE_PENDING,
) -> None:
    """Render one holding as a merged row + chevron toggle with expanded card.

    This is the inner implementation.  Production callers must use
    ``_render_one_holding_fragment`` (the ``st.fragment``-wrapped version) so
    that each row gets an isolated render cycle in Streamlit (spec §7).

    ``cached_case``: when provided (not ``_CASE_PENDING``), skips the Gemini
    call and uses the pre-fetched result.  Pass ``_CASE_PENDING`` (default)
    to fall back to the live path (tests and first-render edge cases only).
    """
    from adapters.visualization.price_cache import (  # noqa: PLC0415
        fetch_price_history,
        fetch_prices,
    )

    card = fetch_card(ticker)
    verdict = Verdict(str(h["verdict"]))
    unrealized = h.get("unrealized_pct")
    unrealized_f = float(unrealized) if unrealized is not None else None
    oneliner = str(h.get("why", ""))

    price_data = fetch_prices((ticker,)).get(ticker, {})
    live_price: float | None = price_data.get("price")

    hist = fetch_price_history(ticker) or {}
    closes: list[float] = hist.get("closes") or []

    cost = implied_cost(live_price, unrealized_f)
    rets = window_returns(closes)

    row_html = render_collapsed_row(
        card,
        verdict=verdict,
        name=ticker,
        unrealized_pct=unrealized_f,
        oneliner=oneliner,
    )

    def _detail() -> None:
        if cached_case is _CASE_PENDING:
            # Background thread not yet done for this ticker — show placeholder
            st.caption(
                "⟳  Case loading in background — return to this tab to see full analysis."
            )
        else:
            # cached_case may be None (fetch failed) or a CaseResult (possibly
            # data_gap=True) — render_expanded_card/_case_html already give
            # both the same honest "no evidence found" treatment.
            st.markdown(
                render_expanded_card(
                    card,
                    case=cached_case,
                    verdict=verdict,
                    name=ticker,
                    unrealized_pct=unrealized_f,
                    means=oneliner,
                    price=live_price,
                    cost=cost,
                    returns=rets,
                    reliability="measured forward; see Trust",
                ),
                unsafe_allow_html=True,
            )

    render_toggle_row(
        row_html=row_html, session_key=f"nr_open_{ticker}", detail=_detail
    )


# Fragment-wrapped version for production use (each row independent render cycle).
# In bare mode (CI/tests), st.fragment silently no-ops — _render_needs_review calls
# _render_one_holding directly so tests can capture the output.
_render_one_holding_fragment: Any = _fragment(_render_one_holding)


def _render_needs_review_html(holdings: list[dict[str, Any]]) -> str:
    rows = []
    for h in holdings:
        if h.get("verdict") not in _NEEDS_REVIEW:
            continue
        ticker = str(h.get("ticker", "?"))
        card = _home_evidence_card(ticker)
        unrealized = h.get("unrealized_pct")
        rows.append(
            render_collapsed_row(
                card,
                verdict=Verdict(str(h["verdict"])),
                name=ticker,
                unrealized_pct=float(unrealized) if unrealized is not None else None,
                oneliner=str(h.get("why", "")),
            )
        )
    if not rows:
        return (
            '<div class="ws-card" style="padding:12px 16px;color:#1F9254">'
            "Nothing needs review this week — all positions within discipline.</div>"
        )
    return f'<div class="ws-card" style="padding:0">{"".join(rows)}</div>'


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
                st.session_state["home_review_rebuild_error"] = True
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


def _render_needs_review_status(cards: list[tuple[str, dict[str, Any]]]) -> None:
    """Single status region for the needs-review evidence fetch.

    One live progress bar while fetching; auto-lands on "Evidence ready" with
    exactly one full rerun once every holding is done (so the per-row
    expanders, rendered outside this fragment's scope, pick up the finished
    ``cases`` dict) — no Fetch/Refresh button, ever.

    This is the inner implementation; production callers must use
    ``_render_needs_review_status_fragment`` (mirrors ``_render_one_holding`` /
    ``_render_one_holding_fragment``) so the status region gets its own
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


_render_needs_review_status_fragment: Any = _fragment(run_every=timedelta(seconds=2))(
    _render_needs_review_status
)


_VERDICT_FILTER_KEY = "nr_verdict_filter"  # "all" | "REDUCE" | "TRIM" | "REVIEW"


def _render_verdict_filter_chips(holdings: list[dict[str, Any]]) -> str:
    """Render All/Reduce/Trim/Review chip buttons above the Needs Review list.

    Returns the currently-selected filter value ("all" or a Verdict string).
    Uses st.session_state (not a widget's own return) so the selection
    survives the fragment reruns that redraw individual rows.
    """
    counts: dict[str, int] = {"REDUCE": 0, "TRIM": 0, "REVIEW": 0}
    for h in holdings:
        v = h.get("verdict")
        if v in counts:
            counts[v] += 1
    total = sum(counts.values())
    current = st.session_state.get(_VERDICT_FILTER_KEY, "all")

    labels = [
        ("all", f"All ({total})"),
        ("REDUCE", f"Reduce ({counts['REDUCE']})"),
        ("TRIM", f"Trim ({counts['TRIM']})"),
        ("REVIEW", f"Review ({counts['REVIEW']})"),
    ]
    cols = st.columns(4)
    for col, (value, label) in zip(cols, labels):
        with col:
            if st.button(
                label,
                key=f"nr_filter_{value}",
                type="primary" if current == value else "secondary",
                use_container_width=True,
            ):
                st.session_state[_VERDICT_FILTER_KEY] = value
                st.rerun()
    return str(st.session_state.get(_VERDICT_FILTER_KEY, "all"))


def _render_needs_review(holdings: list[dict[str, Any]], reports_dir: str) -> None:
    """Render holdings using background-fetched case data (fully automatic)."""
    cards = _needs_review_cards(holdings)
    if not cards:
        st.markdown(_render_needs_review_html([]), unsafe_allow_html=True)
        return

    summarizer = select_case_summarizer()

    if _HOME_CASES_KEY not in st.session_state:
        st.session_state[_HOME_CASES_KEY] = {}
        st.session_state[_HOME_FETCH_STARTED_KEY] = False
        st.session_state[_HOME_FETCH_LANDED_KEY] = False

    cases: dict[str, Any] = st.session_state[_HOME_CASES_KEY]

    _ensure_evidence_fetch_started(cards, summarizer, cases, reports_dir)
    _render_needs_review_status_fragment(cards)

    selected = _render_verdict_filter_chips([h for _, h in cards])
    visible = (
        cards
        if selected == "all"
        else [(ticker, h) for ticker, h in cards if h.get("verdict") == selected]
    )

    for ticker, h in visible:
        cached = cases.get(ticker, _CASE_PENDING)
        _render_one_holding_fragment(ticker, h, summarizer, cached)


def _render_doing_well(holdings: list[dict[str, Any]], reports_dir: str) -> None:
    """HOLD/ADD_OK holdings — same expandable-row treatment as Needs Review,
    just nothing flagged. Upgrades the old one-line 'Holding steady · N' caption."""
    from adapters.visualization.price_cache import (  # noqa: PLC0415
        fetch_price_history,
        fetch_prices,
    )

    steady = [h for h in holdings if h.get("verdict") in ("HOLD", "ADD_OK")]
    if not steady:
        return
    st.markdown(
        f'<div class="ri-sec">HOLDING STEADY — {len(steady)}, NOTHING TO ACTION</div>',
        unsafe_allow_html=True,
    )
    summarizer = select_case_summarizer()
    for h in steady:
        ticker = str(h["ticker"])
        card = fetch_card(ticker)
        verdict = Verdict(str(h["verdict"]))
        unrealized = h.get("unrealized_pct")
        unrealized_f = float(unrealized) if unrealized is not None else None
        row_html = render_collapsed_row(
            card,
            verdict=verdict,
            name=ticker,
            unrealized_pct=unrealized_f,
            oneliner=str(h.get("why", "")),
        )

        def _detail(
            ticker: str = ticker,
            card: Any = card,
            verdict: Verdict = verdict,
            unrealized_f: float | None = unrealized_f,
            h: dict[str, Any] = h,
        ) -> None:
            price_data = fetch_prices((ticker,)).get(ticker, {})
            live_price = price_data.get("price")
            hist = fetch_price_history(ticker) or {}
            closes = hist.get("closes") or []
            cost = implied_cost(live_price, unrealized_f)
            rets = window_returns(closes)
            case = get_case_on_expand(
                ticker,
                card,
                news=personal_case_news(ticker),
                expanded=True,
                summarizer=summarizer,
                extra_facts=personal_case_extra_facts(
                    ticker, verdict=str(h.get("verdict", "")), why=str(h.get("why", ""))
                ),
                cache_path=f"{reports_dir}/home_cited_cases.json",
            )
            st.markdown(
                render_expanded_card(
                    card,
                    case=case,
                    verdict=verdict,
                    name=ticker,
                    unrealized_pct=unrealized_f,
                    means=str(h.get("why", "")),
                    price=live_price,
                    cost=cost,
                    returns=rets,
                    reliability="measured forward; see Trust",
                ),
                unsafe_allow_html=True,
            )

        render_toggle_row(
            row_html=row_html, session_key=f"steady_open_{ticker}", detail=_detail
        )


def _render_honesty_line_html() -> str:
    return (
        '<div style="margin-top:12px;font-size:12px;color:#5b7178;background:#fff;'
        'border:1px dashed #dde7e9;border-radius:10px;padding:9px 13px">'
        "<b>Why doubt us:</b> our return forecasts test = a coin flip, and the ranking signal is "
        "FALSIFIED. We show evidence, never forecasts. "
        '<a href="#" style="color:#0F6E80;font-weight:600;text-decoration:none">'
        "See the proof → Trust</a></div>"
    )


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
    if "book" not in st.session_state:
        ctx = resolve_ui_book_context()
        st.session_state["book"] = ctx.book
        st.session_state["is_sample_book"] = ctx.is_sample

        st.session_state.pop(_HOME_CASES_KEY, None)
        st.session_state.pop(_HOME_FETCH_STARTED_KEY, None)
        st.session_state.pop(_HOME_FETCH_LANDED_KEY, None)

    ver = int(st.session_state.get(_UPLOAD_KEY_VER, 0))
    upload_key = f"ob_csv_uploader_{ver}"

    with st.container(horizontal=True, vertical_alignment="center", gap="medium"):
        st.markdown(_render_onboarding_html(), unsafe_allow_html=True)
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


def _compute_vs_market_1y(holdings: list[dict[str, Any]]) -> float | None:
    """Compute approximate portfolio 1Y return minus SPY 1Y return.

    Uses 252-day window returns (index 4 from window_returns).
    Returns None if SPY data unavailable or no holdings have history.
    """
    from adapters.visualization.price_cache import fetch_price_history  # noqa: PLC0415

    spy_hist = fetch_price_history("SPY") or {}
    spy_closes: list[float] = spy_hist.get("closes") or []
    spy_rets = window_returns(spy_closes)
    if len(spy_rets) < 5 or spy_rets[4] is None:
        return None
    spy_1y = spy_rets[4]

    weighted_returns: list[float] = []
    weights: list[float] = []
    for h in holdings:
        ticker = h.get("ticker", "")
        if not ticker:
            continue
        book_val = float(h.get("book_value") or h.get("cost_basis") or 1.0)
        hist = fetch_price_history(ticker) or {}
        closes: list[float] = hist.get("closes") or []
        rets = window_returns(closes)
        if len(rets) >= 5 and rets[4] is not None:
            weighted_returns.append(float(rets[4]) * book_val)
            weights.append(book_val)

    if not weights:
        return None

    portfolio_1y = sum(weighted_returns) / sum(weights)
    return round(portfolio_1y - spy_1y, 2)


def render(
    path: str | None = None,
    adherence_path: str = _ADHERENCE_PATH,
    reports_dir: str | None = None,
) -> None:
    # ── Landing door — ALWAYS rendered (FIX A: persistent so CSV/manual stay
    #    reachable even when a book/brief is loaded).  Button handlers set
    #    st.session_state["book"] and call st.rerun() so the Front-Desk below
    #    picks up the new book on the next cycle. ──────────────────────────────
    _handle_onboarding()
    _clear_tab_loading_overlay()
    _poll_dashboard_rebuild()

    # Explicit path/reports_dir (tests, or a future personal CLI-driven view)
    # win; production's no-arg call resolves through the book-context resolver
    # so cold start / session upload always land on the right artifacts.
    ctx = resolve_ui_book_context()
    path = path if path is not None else ctx.brief_path
    reports_dir = reports_dir if reports_dir is not None else ctx.reports_dir

    summary = load_brief_summary(path)

    if st.session_state.get(_HOME_BRIEF_PROCESSING_KEY):
        _render_brief_processing_status_fragment()
    elif st.session_state.get("home_brief_rebuild_error"):
        st.error(
            "Dashboard rebuild failed. Check terminal logs or run "
            "`python -m application.cli weekly-brief --holdings data/personal/holdings.csv`."
        )

    # ── If no brief and no session book, nothing to show below the door ──────
    if summary is None and "book" not in st.session_state:
        st.warning(
            "No structured brief found. Run "
            "`python -m application.cli weekly-brief` to generate it "
            "(stays on your machine)."
        )
        return

    if summary is None:
        # Session book present (uploaded or sample) but no brief_summary.json —
        # should not happen in the shipped tree (sample artifacts are
        # committed); offer an honest Run CTA rather than a dead end.
        st.info("Book loaded from session. Run weekly-brief to see Front-Desk vitals.")
        _render_run_brief_gate(ctx, None)
        return

    render_advisor_from_environment()

    days = staleness_days(summary.get("as_of", ""))
    if days is not None and days > 8:
        st.error(
            f"Brief is {days} days old — run "
            "`python -m application.cli weekly-brief` for a fresh one."
        )
    _render_run_brief_gate(ctx, days)

    holdings = summary.get("holdings", [])
    macro = summary.get("macro") or {}
    sys_share = macro.get("systematic_share")

    # ── Hero headline (Research Instrument system) ──────────────────────────────
    regime = summary.get("regime", "?")
    st.markdown(
        '<div class="ri-h1">A research instrument that knows when not to call it.</div>'
        '<div class="ri-sub">It earns trust by staying silent when the evidence is thin.</div>',
        unsafe_allow_html=True,
    )

    # ── Book strip: 4 vitals (ONE net-beta) ────────────────────────────────────
    screen = load_latest_screen(reports_dir)
    cleared = len(screen.get("candidates", [])) if screen else 0
    universe = screen.get("universe_size", 0) if screen else 0
    spy_beta = macro.get("net_beta_by_factor", {}).get("SPY")
    net_beta_val: float | None = float(spy_beta) if spy_beta is not None else None
    need = sum(1 for h in holdings if h.get("verdict") in _NEEDS_REVIEW)
    vs_market = summary.get("vs_market_1y") or _compute_vs_market_1y(holdings)

    st.markdown('<div class="ri-sec">YOUR BOOK — TODAY</div>', unsafe_allow_html=True)
    st.markdown(
        _render_book_strip_html(
            need_review=need,
            total=len(holdings),
            vs_market=vs_market,
            net_beta=net_beta_val,
            regime=str(regime),
            screen_cleared=cleared,
            screen_universe=universe,
        ),
        unsafe_allow_html=True,
    )
    if sys_share is not None:
        st.markdown(_render_book_health_html(float(sys_share)), unsafe_allow_html=True)
    st.markdown(_render_honesty_line_html(), unsafe_allow_html=True)

    # ── Concentration flags (optional — keep if present) ─────────────────────
    concentration = summary.get("concentration", [])
    if concentration:
        st.markdown(
            f'<div class="ri-sec">{tooltip("Concentrated risk","CONCENTRATION FLAGS")}</div>',
            unsafe_allow_html=True,
        )
        for flag in concentration:
            pill = status_pill_html(
                "warning" if flag.get("soft_warning") else "danger", "FLAG"
            )
            st.markdown(
                f'<div class="ws-card" style="padding:8px 14px;margin-bottom:6px;">'
                f"{pill} {flag.get('descriptor', '')}"
                "</div>",
                unsafe_allow_html=True,
            )
        st.divider()

    # ── Needs-review rows ────────────────────────────────────────────────────────
    st.markdown(
        '<div class="ri-sec">NEEDS REVIEW — A RULE FIRED, YOUR CALL</div>',
        unsafe_allow_html=True,
    )
    _render_needs_review(holdings, reports_dir)

    _render_doing_well(holdings, reports_dir)

    if any(h.get("verdict") in _NEEDS_REVIEW for h in holdings) or any(
        h.get("verdict") in ("HOLD", "ADD_OK") for h in holdings
    ):
        st.markdown(render_verdict_rubric_block(), unsafe_allow_html=True)

    # ── Credibility panel: what we know / don't know / still testing ─────────
    # Placed at the end of the tab — reference material for after the user has
    # seen their book, not a wall to scroll past before it.
    st.markdown(_home_evidence_record_html(), unsafe_allow_html=True)

    # ── Footer: brief as download, not an inline dump ────────────────────────────
    md = load_weekly_brief(path.replace("brief_summary.json", "weekly_brief.md"))
    if md:
        st.download_button(
            "⬇ Download full weekly brief (.md)", md, file_name="weekly_brief.md"
        )
