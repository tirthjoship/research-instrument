"""Dashboard data loader — SQLite + JSON loading with graceful defaults.

All functions return sensible defaults (empty list, empty dict, None) on missing data.
No tab should crash from missing data.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, cast

from application.weekly_review_use_case import WeeklyReview, review_from_dict
from domain.corroboration_models import (
    CandidateSnapshot,
    DirectionalView,
    HarvestedClaim,
    OurReadout,
    Stance,
)
from domain.models import Holding, StockRecommendation

logger = logging.getLogger(__name__)

# Matches screen_<YYYY-MM-DD>.json only — excludes sidecar files that also start
# with "screen_" (e.g. screen_cited_cases.json, screen_ic_<date>.json), which
# otherwise sort alongside real reports and can be mistaken for "the latest".
_SCREEN_REPORT_RE = re.compile(r"^screen_\d{4}-\d{2}-\d{2}\.json$")


def is_screen_report_filename(name: str) -> bool:
    """True if `name` is a real screen_<date>.json report, not a sidecar file
    (screen_cited_cases.json, screen_ic_<date>.json) that happens to share the
    screen_ prefix."""
    return bool(_SCREEN_REPORT_RE.match(name))


@dataclass(frozen=True)
class CorroborationTabView:
    """Visualization-layer DTO for corroboration data. Not a domain type."""

    ticker: str
    as_of: date
    claims: tuple[HarvestedClaim, ...]
    snapshot: CandidateSnapshot | None
    our_readout: OurReadout | None  # populated by caller from AnalysisResult
    directional_views: tuple[DirectionalView, ...]


def _compute_directional_views(claims: list[HarvestedClaim]) -> list[DirectionalView]:
    """Derive a single DirectionalView from claims (evidence-consensus level)."""
    if not claims:
        return []
    total_w = sum(c.reliability_weight for c in claims)
    if total_w == 0.0:
        return []
    bull_w = sum(c.reliability_weight for c in claims if c.stance == Stance.BULLISH)
    bear_w = sum(c.reliability_weight for c in claims if c.stance == Stance.BEARISH)
    evidence_weight_pct = bull_w / total_w
    if evidence_weight_pct >= 0.70:
        tilt = "LEAN_IN"
    elif evidence_weight_pct >= 0.45:
        tilt = "HOLD"
    elif evidence_weight_pct >= 0.20:
        tilt = "LEAN_OUT"
    else:
        tilt = "AVOID"
    if bull_w > bear_w:
        net_stance = Stance.BULLISH
    elif bear_w > bull_w:
        net_stance = Stance.BEARISH
    else:
        net_stance = Stance.NEUTRAL
    return [
        DirectionalView(
            group_kind="sector",
            group_name="Evidence consensus",
            net_stance=net_stance,
            mean_convergence=evidence_weight_pct,
            your_exposure_pct=0.0,
            evidence_weight_pct=evidence_weight_pct,
            tilt=tilt,
        )
    ]


def _build_corroboration_view(
    ticker: str,
    store: Any,
) -> "CorroborationTabView | None":
    """Build CorroborationTabView from a store instance (real or fake)."""
    run_id = store.latest_run_id()
    if run_id is None:
        return None
    all_claims: list[HarvestedClaim] = store.load_run(run_id)
    ticker_claims = [c for c in all_claims if c.ticker == ticker]
    candidates: list[CandidateSnapshot] = store.load_candidates(run_id)
    snapshot = next((c for c in candidates if c.ticker == ticker), None)
    return CorroborationTabView(
        ticker=ticker,
        as_of=date.today(),
        claims=tuple(ticker_claims),
        snapshot=snapshot,
        our_readout=None,
        directional_views=tuple(_compute_directional_views(ticker_claims)),
    )


def load_corroboration_snapshot(
    ticker: str,
    db_path: str = "data/recommendations.db",
) -> "CorroborationTabView | None":
    """Load latest corroboration snapshot for ticker. Returns None on missing DB or store error."""
    if not Path(db_path).exists():
        return None
    try:
        from adapters.data.corroboration_store import CorroborationStore

        with sqlite3.connect(db_path) as conn:
            store = CorroborationStore(conn)
            store.init_schema()
            return _build_corroboration_view(ticker=ticker, store=store)
    except Exception as e:
        logger.warning("corroboration snapshot load failed for %s: %s", ticker, e)
        return None


def load_backtest_reports(reports_dir: str) -> list[dict[str, Any]]:
    """Load all backtest JSON reports from a directory, sorted by name (newest last)."""
    path = Path(reports_dir)
    if not path.exists():
        return []
    files = sorted(path.glob("backtest_report_*.json"))
    results: list[dict[str, Any]] = []
    for f in files:
        try:
            results.append(json.loads(f.read_text()))
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("Failed to load %s: %s", f, e)
    return results


def load_recommendations(
    db_path: str,
    week_start: str | None = None,
) -> list[StockRecommendation]:
    """Load recommendations from SQLite. Returns empty list if DB missing."""
    if not Path(db_path).exists():
        return []
    try:
        from adapters.data.sqlite_store import SQLiteStore

        store = SQLiteStore(db_path)
        return store.get_recommendations(week_start=week_start)
    except Exception as e:
        logger.warning("Failed to load recommendations: %s", e)
        return []


def load_recommendations_latest(db_path: str) -> list[Any]:
    """Load most recent week's recommendations sorted by composite_score desc."""
    try:
        if not Path(db_path).exists():
            return []
        from adapters.data.sqlite_store import SQLiteStore

        store = SQLiteStore(db_path)
        recs = store.get_recommendations()
        if not recs:
            return []
        latest_week = max(r.week_start for r in recs)
        latest = [r for r in recs if r.week_start == latest_week]
        latest.sort(key=lambda r: r.composite_score, reverse=True)
        return latest
    except Exception:
        return []


def load_holdings(db_path: str) -> list[Holding]:
    """Load holdings from SQLite. Returns empty list if DB missing."""
    if not Path(db_path).exists():
        return []
    try:
        from adapters.data.sqlite_store import SQLiteStore

        store = SQLiteStore(db_path)
        return store.get_holdings()
    except Exception as e:
        logger.warning("Failed to load holdings: %s", e)
        return []


def load_watchlist(db_path: str) -> list[dict[str, str]]:
    """Load watchlist from SQLite. Returns empty list if DB missing."""
    if not Path(db_path).exists():
        return []
    try:
        from adapters.data.sqlite_store import SQLiteStore

        store = SQLiteStore(db_path)
        return store.get_watchlist()
    except Exception as e:
        logger.warning("Failed to load watchlist: %s", e)
        return []


def load_evaluation_runs(
    db_path: str,
    eval_type: str | None = None,
) -> list[Any]:
    """Load evaluation runs from SQLite. Returns empty list if DB missing."""
    if not Path(db_path).exists():
        return []
    try:
        from adapters.data.sqlite_store import SQLiteStore

        store = SQLiteStore(db_path)
        return store.get_evaluation_runs(eval_type=eval_type)
    except Exception as e:
        logger.warning("Failed to load evaluation runs: %s", e)
        return []


def load_shap_importance(json_path: str) -> dict[str, dict[str, float]]:
    """Load SHAP importance JSON. Returns {feature: {mean, std, cv, ...}}."""
    path = Path(json_path)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError) as e:
        logger.warning("Failed to load SHAP: %s", e)
        return {}


def load_ablation_results(reports_dir: str) -> list[dict[str, Any]]:
    """Load Phase 3B ablation results from validation JSON."""
    path = Path(reports_dir)
    if not path.exists():
        return []
    files = sorted(path.glob("phase3b_validation_*.json"))
    if not files:
        return []
    try:
        data = json.loads(files[-1].read_text())
        return data.get("ablation_results", [])
    except (json.JSONDecodeError, OSError) as e:
        logger.warning("Failed to load ablation: %s", e)
        return []


def load_supply_chains(yaml_path: str) -> dict[str, Any]:
    """Load supply chain YAML config. Returns empty dict if missing."""
    path = Path(yaml_path)
    if not path.exists():
        return {}
    try:
        import yaml

        result: dict[str, Any] = yaml.safe_load(path.read_text()) or {}
        return result
    except Exception as e:
        logger.warning("Failed to load supply chains: %s", e)
        return {}


def load_spy_sparkline() -> dict[str, Any]:
    """Fetch SPY intraday 1d/5m data for header sparkline.

    Returns dict with keys: prices, times, current, open, change_pct, high, low.
    Returns {} on any failure (network, missing yfinance, market closed).
    """
    try:
        import yfinance as yf

        ticker = yf.Ticker("SPY")
        hist = ticker.history(period="1d", interval="5m")
        if hist.empty:
            return {}
        prices = hist["Close"].tolist()
        times = [str(t) for t in hist.index.tolist()]
        current = float(prices[-1])
        open_price = float(hist["Open"].iloc[0])
        high = float(hist["High"].max())
        low = float(hist["Low"].min())
        change_pct = ((current - open_price) / open_price) * 100 if open_price else 0.0
        return {
            "prices": prices,
            "times": times,
            "current": current,
            "open": open_price,
            "change_pct": change_pct,
            "high": high,
            "low": low,
        }
    except Exception as e:
        logger.warning("Failed to load SPY sparkline: %s", e)
        return {}


def load_trades(db_path: str, ticker: str | None = None) -> list[Any]:
    """Load tracked trades. Returns empty list if DB missing."""
    if not Path(db_path).exists():
        return []
    try:
        from adapters.data.sqlite_store import SQLiteStore

        store = SQLiteStore(db_path)
        return store.get_trades(ticker=ticker)
    except Exception as e:
        logger.warning("Failed to load trades: %s", e)
        return []


def load_outcomes(db_path: str, ticker: str | None = None) -> list[Any]:
    """Load trade outcomes. Returns empty list if DB missing."""
    if not Path(db_path).exists():
        return []
    try:
        from adapters.data.sqlite_store import SQLiteStore

        store = SQLiteStore(db_path)
        return store.get_trade_outcomes(ticker=ticker)
    except Exception as e:
        logger.warning("Failed to load outcomes: %s", e)
        return []


def load_weight_history(db_path: str) -> list[Any]:
    """Load weight adjustment history from SQLite. Returns empty list if DB missing."""
    if not Path(db_path).exists():
        return []
    try:
        from adapters.data.sqlite_store import SQLiteStore

        return SQLiteStore(db_path).get_weight_history()
    except Exception as e:
        logger.warning("Failed to load weight history: %s", e)
        return []


def load_learned_rules(db_path: str) -> list[Any]:
    """Load learned rules from SQLite. Returns empty list if DB missing."""
    if not Path(db_path).exists():
        return []
    try:
        from adapters.data.sqlite_store import SQLiteStore

        return SQLiteStore(db_path).get_learned_rules()
    except Exception as e:
        logger.warning("Failed to load learned rules: %s", e)
        return []


def load_scan_distribution(
    store: Any, scan_date: str | None = None
) -> list[dict[str, Any]]:
    """Return the full candidate distribution for the given scan_date.

    Thin wrapper over store.get_scan_candidates. Returns all rows (surfaced
    and non-surfaced) so the dashboard can render an honest empty-state when
    the surfaced list is empty.
    """
    try:
        return store.get_scan_candidates(scan_date=scan_date)
    except Exception as e:
        logger.warning("Failed to load scan distribution: %s", e)
        return []


def load_scan_timestamp(reports_dir: str = "data/reports") -> str | None:
    """Find most recent backtest report and return formatted timestamp string.

    Extracts timestamp from filename: backtest_report_YYYYMMDD_HHMMSS.json
    Returns formatted string like "Jun 03, 2026 at 02:15 PM", or None if no reports.
    """
    import datetime

    path = Path(reports_dir)
    if not path.exists():
        return None
    files = sorted(path.glob("backtest_report_*.json"))
    if not files:
        return None
    latest = files[-1]
    stem = latest.stem  # e.g. "backtest_report_20260603_021500"
    parts = stem.split("_", 2)  # ["backtest", "report", "20260603_021500"]
    if len(parts) < 3:
        return None
    ts_str = parts[2]  # "20260603_021500"
    try:
        dt = datetime.datetime.strptime(ts_str, "%Y%m%d_%H%M%S")
        return dt.strftime("%b %d, %Y at %I:%M %p")
    except ValueError:
        return None


def load_weekly_brief(path: str = "data/personal/weekly_brief.md") -> str | None:
    """Read the generated weekly-brief markdown; None if not yet generated."""
    p = Path(path)
    if not p.exists():
        return None
    return p.read_text()


def load_brief_summary(
    path: str = "data/personal/brief_summary.json",
) -> dict[str, Any] | None:
    """Structured weekly-brief summary written by the weekly-brief CLI."""
    import os  # noqa: PLC0415

    import streamlit as st  # noqa: PLC0415

    abs_path = os.path.abspath(path)
    # The file's mtime is part of the cache key. Keying on the path alone
    # memoised a None for a not-yet-written session brief (the "Run brief"
    # temp path is read while the rebuild is still running), so Home kept
    # showing "no brief yet" for the full TTL after the rebuild finished.
    try:
        mtime_ns: int | None = os.stat(abs_path).st_mtime_ns
    except OSError:
        mtime_ns = None

    @st.cache_data(ttl=300)
    def _load(p: str, mtime_key: int | None) -> dict[str, Any] | None:
        _p = Path(p)
        if not _p.exists():
            return None
        try:
            return cast(dict[str, Any], json.loads(_p.read_text()))
        except (json.JSONDecodeError, OSError):
            return None

    return _load(abs_path, mtime_ns)


def load_weekly_review(path: str) -> WeeklyReview | None:
    """weekly_review.json next to the brief; None if absent or malformed.

    Cached on (absolute path, mtime_ns) like :func:`load_brief_summary`, so a
    review written by a "Run brief" rebuild shows on the next rerun.
    """
    import os  # noqa: PLC0415

    import streamlit as st  # noqa: PLC0415

    abs_path = os.path.abspath(path)
    try:
        mtime_ns: int | None = os.stat(abs_path).st_mtime_ns
    except OSError:
        mtime_ns = None

    @st.cache_data(ttl=300, show_spinner=False)
    def _load(p: str, mtime_key: int | None) -> WeeklyReview | None:
        if mtime_key is None:
            return None
        try:
            return review_from_dict(json.loads(Path(p).read_text()))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logger.warning(
                "weekly review unreadable (%s); treating as absent",
                type(exc).__name__,
            )
            return None

    return _load(abs_path, mtime_ns)


def load_screen_history(reports_dir: str = "data/reports") -> list[dict[str, Any]]:
    """All weekly screens, newest first: as_of, universe_size, n_candidates,
    abstained. Excludes screen_ic_*; skips unreadable files."""
    out: list[dict[str, Any]] = []
    for f in sorted(Path(reports_dir).glob("screen_*.json"), reverse=True):
        if not _SCREEN_REPORT_RE.match(f.name):
            continue
        try:
            d = json.loads(f.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        out.append(
            {
                "as_of": d.get("as_of", f.stem.replace("screen_", "")),
                "universe_size": d.get("universe_size", 0),
                "n_candidates": len(d.get("candidates", [])),
                "abstained": bool(d.get("abstained", False)) or not d.get("candidates"),
            }
        )
    return out


def load_latest_screen(reports_dir: str = "data/reports") -> dict[str, Any] | None:
    """Newest screen_<date>.json (full ranked distribution). Excludes screen_ic_*."""
    import os  # noqa: PLC0415

    import streamlit as st  # noqa: PLC0415

    abs_dir = os.path.abspath(reports_dir)

    @st.cache_data(ttl=300)
    def _load(d: str) -> dict[str, Any] | None:
        candidates = sorted(
            f for f in Path(d).glob("screen_*.json") if _SCREEN_REPORT_RE.match(f.name)
        )
        if not candidates:
            return None
        try:
            return cast(dict[str, Any], json.loads(candidates[-1].read_text()))
        except (json.JSONDecodeError, OSError):
            return None

    return _load(abs_dir)


def load_latest_screened(reports_dir: str = "data/reports") -> dict[str, Any] | None:
    """Load newest screened_<date>.json (SP3 blended). Falls back to screen_<date>.json.

    Returns dict with key 'rows' (list of ScreenedRow dicts) if screened file found,
    or standard screen dict with key 'candidates' if falling back.
    The caller checks for 'rows' key to distinguish.

    The screened_<date>.json sidecar only ever contains {as_of,
    corroboration_run_date, rows} -- it never carries universe_size/
    diagnostics/candidates (see screen_commands.py::_write_screened_json).
    Callers like build_header_html() need those fields for the Universe/
    Cleared/Shown summary tiles, so they're merged in here from the
    underlying screen_<date>.json when available -- otherwise those tiles
    silently show 0/0/0 despite real candidates being listed below (caught
    testing this locally: the committed Cloud data never has this sidecar
    committed, so production isn't affected, but any local
    screen-candidates run always writes both files).
    """
    screened = sorted(Path(reports_dir).glob("screened_*.json"))
    if screened:
        try:
            data = cast(dict[str, Any], json.loads(screened[-1].read_text()))
            data["_source"] = "screened"
            underlying = load_latest_screen(reports_dir)
            if underlying:
                for key in ("universe_size", "diagnostics", "candidates"):
                    data.setdefault(key, underlying.get(key))
            return data
        except (json.JSONDecodeError, OSError):
            pass

    screen = load_latest_screen(reports_dir)
    if screen:
        screen["_source"] = "screen"
    return screen


def load_combined_screen(reports_dirs: list[str]) -> dict[str, Any] | None:
    """Load and merge the latest screen/screened data from multiple report
    directories, for the Screener tab's US+Canada combined market view.

    Calls load_latest_screened() per directory (not load_latest_screen) so
    this correctly handles whichever format each directory's latest snapshot
    is in -- the raw {candidates, universe_size, diagnostics} format, or the
    SP3-blended {rows, ...} sidecar format -- matching the same _source
    dispatch already used by research_candidates.py::render().

    Degrades honestly if one directory has no snapshot: returns whatever the
    other directory has, rather than erroring the whole tab (DATA-GAP
    pattern already used throughout this codebase). Returns None only if
    NONE of the given directories have a snapshot.
    """
    loaded = [d for d in (load_latest_screened(rd) for rd in reports_dirs) if d]
    if not loaded:
        return None
    if len(loaded) == 1:
        return loaded[0]

    as_of = max(d["as_of"] for d in loaded)
    if all(d.get("_source") == "screened" for d in loaded):
        rows = [row for d in loaded for row in d.get("rows", [])]
        rows.sort(key=lambda r: r.get("composite", 0), reverse=True)
        return {"as_of": as_of, "_source": "screened", "rows": rows}

    candidates = [c for d in loaded for c in d.get("candidates", [])]
    candidates.sort(key=lambda c: c.get("composite", 0), reverse=True)
    merged: dict[str, Any] = {
        "as_of": as_of,
        "_source": "screen",
        "candidates": candidates,
        "universe_size": sum(d.get("universe_size", 0) or 0 for d in loaded),
    }
    diags = [d["diagnostics"] for d in loaded if d.get("diagnostics")]
    if diags:
        merged["diagnostics"] = {
            key: sum(diag[key] for diag in diags if key in diag)
            for key in ("cleared", "scanned")
            if any(key in diag for diag in diags)
        }
    return merged


def staleness_days(iso_date: str) -> int | None:
    """Days since iso_date (YYYY-MM-DD prefix tolerated). None if unparseable."""
    try:
        then = date.fromisoformat(iso_date[:10])
    except (ValueError, TypeError):
        return None
    return (date.today() - then).days


def load_adherence_log(
    path: str = "data/personal/adherence_log.jsonl",
) -> list[dict[str, Any]]:
    """Resolved Unit C adherence records (append-only JSONL written by the
    adherence-report CLI). Each line: ticker, verdict, flag_date,
    actual_cut_fraction, label, gap_cad, gap_bps. Defensive per-line parse;
    returns [] if the file is absent. Newest flag_date last."""
    p = Path(path)
    if not p.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    rows.sort(key=lambda r: str(r.get("flag_date", "")))
    return rows
