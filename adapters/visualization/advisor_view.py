"""Advisor section for the weekly brief tab: reads the private ledger's advice.

Owner-only: the section reads the ledger only on a local runtime or when the
deploy sets the ADVISOR_OWNER_MODE secret to "1". A hosted app without that
secret never shows the owner's holdings, whoever passes the app password.
Data stays in memory only; nothing is written to disk on the host.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

import streamlit as st

from application.advise_use_case import load_explainers
from application.advisor_ledger import open_advice, resolve_ledger_root, route_subject
from application.runtime_guard import is_local_runtime

_KIND_ORDER = ("trim", "route", "glide", "stop_adding", "review")
_KIND_LABELS = {
    "trim": "Trim",
    "route": "Route",
    "glide": "Glide",
    "stop_adding": "Stop adding",
    "review": "Review",
}
if TYPE_CHECKING:
    from application.weekly_review_use_case import WeeklyReview

FetchFn = Callable[[str, dict[str, str]], str]
OWNER_ONLY_CAPTION = "Private ledger not connected (owner-only)"
MODE_LEDGER = "Logged to your private ledger"
MODE_PREVIEW = "Preview — ledger not connected, nothing logged"
MODE_SAMPLE = "Sample book — illustration, nothing logged"
_log = logging.getLogger(__name__)


def _http_fetch(url: str, headers: dict[str, str]) -> str:
    req = urllib.request.Request(url, headers=headers)  # noqa: S310 - fixed https URL
    with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
        return str(resp.read().decode("utf-8"))


@st.cache_data(ttl=3600, show_spinner=False)
def _cached_fetch(url: str, headers: dict[str, str]) -> str:
    """Remote read cached for an hour; raises on failure so errors are never cached."""
    return _http_fetch(url, headers)


def _latest(text: str) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    if not rows:
        return []
    latest = max(str(r.get("as_of", "")) for r in rows)
    return [r for r in rows if str(r.get("as_of", "")) == latest]


def _rows(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _remote_text(
    name: str, repo: str, token: str, fetch: FetchFn, optional: bool
) -> str:
    url = f"https://api.github.com/repos/{repo}/contents/{name}.jsonl"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github.raw+json",
    }
    try:
        return fetch(url, headers)
    except urllib.error.HTTPError as exc:
        if optional and exc.code == 404:
            return ""  # file not created yet (no decisions/closures so far)
        raise


def load_open_items(
    local_root: str | None,
    month: str,
    repo: str = "tirthjoship/research-instrument-ledger",
    token: str | None = None,
    fetch: FetchFn = _cached_fetch,
) -> list[dict[str, Any]] | None:
    """Open actionable items across all runs, or None when the ledger is unreachable."""
    texts: dict[str, str] = {}
    try:
        names = ("advice", "decisions", "closures")
        if local_root is not None and (Path(local_root) / "advice.jsonl").is_file():
            for name in names:
                path = Path(local_root) / f"{name}.jsonl"
                texts[name] = path.read_text() if path.is_file() else ""
        elif token:
            for name in names:
                texts[name] = _remote_text(
                    name, repo, token, fetch, optional=name != "advice"
                )
        else:
            return None
        return open_advice(
            _rows(texts["advice"]),
            _rows(texts["decisions"]),
            _rows(texts["closures"]),
            month,
        )
    except (ValueError, KeyError) as exc:  # json.JSONDecodeError subclasses ValueError
        _log.warning(
            "advisor ledger malformed (%s); treating as not connected",
            type(exc).__name__,
        )
        return None
    except Exception as exc:  # noqa: BLE001 - never raise into the tab
        _log.warning("advisor ledger fetch failed (%s)", type(exc).__name__)
        return None


def load_latest_advice(
    local_root: str | None,
    repo: str = "tirthjoship/research-instrument-ledger",
    token: str | None = None,
    fetch: FetchFn = _cached_fetch,
) -> list[dict[str, Any]] | None:
    """Latest as_of's advice rows, or None when the ledger is unreachable."""
    try:
        if local_root is not None:
            path = Path(local_root) / "advice.jsonl"
            if path.is_file():
                return _latest(path.read_text())
        if token:
            url = f"https://api.github.com/repos/{repo}/contents/advice.jsonl"
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github.raw+json",
            }
            return _latest(fetch(url, headers))
    except ValueError as exc:  # json.JSONDecodeError subclasses ValueError
        _log.warning(
            "advisor ledger malformed (%s); treating as not connected",
            type(exc).__name__,
        )
        return None
    except Exception as exc:  # noqa: BLE001 - never raise into the tab
        _log.warning("advisor ledger fetch failed (%s)", type(exc).__name__)
        return None
    return None


def _fmt_shares(v: Any) -> str:
    return "" if v is None else f"{v:g}"


def _fmt_cad(v: Any) -> str:
    return "" if v is None else f"{v:,.0f}"


def summary_line(items: list[dict[str, Any]]) -> str:
    counts = Counter(str(r.get("kind")) for r in items)
    parts = [f"{counts[k]} {k.replace('_', ' ')}" for k in _KIND_ORDER if counts[k]]
    return "This week: " + (", ".join(parts) if parts else "no advice items")


def _secret_token() -> str | None:
    try:
        value = st.secrets.get("PRIVATE_LEDGER_TOKEN")
    except Exception:  # noqa: BLE001 - no secrets.toml locally
        return None
    return str(value) if value else None


def _owner_mode_secret() -> str | None:
    try:
        value = st.secrets.get("ADVISOR_OWNER_MODE")
    except Exception:  # noqa: BLE001 - no secrets.toml locally
        return None
    return None if value is None else str(value)


def owner_view_allowed(
    is_local: Callable[[], bool] | None = None,
    owner_mode: Callable[[], str | None] | None = None,
) -> bool:
    """True on a local runtime, or when the owner-only secret is exactly "1"."""
    local = is_local or is_local_runtime
    mode = owner_mode or _owner_mode_secret
    return local() or mode() == "1"


def load_voided_keys(
    local_root: str | None,
    token: str | None = None,
    fetch: FetchFn = _cached_fetch,
    repo: str = "tirthjoship/research-instrument-ledger",
) -> set[str]:
    """Advice keys closed as void; empty when the ledger is unreachable."""
    try:
        path = None if local_root is None else Path(local_root) / "closures.jsonl"
        if local_root is not None and (Path(local_root) / "advice.jsonl").is_file():
            text = path.read_text() if path is not None and path.is_file() else ""
        elif token:
            text = _remote_text("closures", repo, token, fetch, optional=True)
        else:
            return set()
        return {str(r["advice_key"]) for r in _rows(text) if r.get("reason") == "void"}
    except Exception as exc:  # noqa: BLE001 - never raise into the tab
        _log.warning("advisor voids unreadable (%s)", type(exc).__name__)
        return set()


@dataclass(frozen=True)
class ActOnRow:
    headline: str
    why: str
    explainer: str
    routes: tuple[str, ...]
    logged: bool
    kind: str


_WEIGHT = re.compile(r"(\d+(?:\.\d+)?)% of the book")


def _subject(item: dict[str, Any]) -> str:
    return str(item.get("ticker") or item.get("sector") or "")


def _where(item: dict[str, Any]) -> str:
    acct = item.get("account_type")
    return f" in {acct}" if acct else ""


def _money(item: dict[str, Any]) -> str:
    amt = item.get("amount_cad")
    return f" (≈${float(amt):,.0f})" if amt else ""


def _headline(item: dict[str, Any]) -> str:
    kind = str(item.get("kind", ""))
    name = _subject(item)
    if kind == "trim":
        sh = item.get("shares")
        size = f" ~{float(sh):.1f} sh" if sh else ""
        return f"Trim {name}{size}{_where(item)}{_money(item)}"
    if kind == "stop_adding":
        m = _WEIGHT.search(str(item.get("reason") or ""))
        return f"Stop adding: {name}" + (f" ({m.group(1)}%)" if m else "")
    return f"{_KIND_LABELS.get(kind, kind)} {name}".strip()


def act_on_rows(
    items: list[dict[str, Any]],
    voided: set[str],
    logged: bool,
    explainers: dict[str, Any] | None = None,
) -> list[ActOnRow]:
    """Act-on rows: voided items and their routes hidden, routes nested, no key text."""
    ex = explainers or {}
    live = [r for r in items if str(r.get("key")) not in voided]
    routes: dict[str, list[str]] = {}
    for r in live:
        if r.get("kind") != "route":
            continue
        subject = route_subject(str(r.get("key")))
        if subject is None or subject in voided or not r.get("amount_cad"):
            continue
        parent = next((p for p in live if str(p.get("key")) == subject), None)
        where = _where(r) or (_where(parent) if parent else "")
        routes.setdefault(subject, []).append(f"→ {_subject(r)}{where}{_money(r)}")
    order = {k: i for i, k in enumerate(_KIND_ORDER)}
    body = sorted(
        (r for r in live if r.get("kind") in order and r.get("kind") != "route"),
        key=lambda r: order[str(r["kind"])],
    )
    out: list[ActOnRow] = []
    for r in body:
        info = ex.get(str(r.get("explainer") or ""), {})
        out.append(
            ActOnRow(
                headline=_headline(r),
                why=str(r.get("reason") or ""),
                explainer=str(info.get("what", "")) if isinstance(info, dict) else "",
                routes=tuple(routes.get(str(r.get("key")), [])),
                logged=logged,
                kind=str(r["kind"]),
            )
        )
    return out


def act_on_count(rows: list[ActOnRow]) -> int:
    """Rows that need a decision: trims and stop-adding."""
    return sum(1 for r in rows if r.kind in {"trim", "stop_adding"})


def _explainers() -> dict[str, Any]:
    try:
        return load_explainers()
    except Exception:  # noqa: BLE001 - explainers are optional decoration
        return {}


def resolve_act_on(
    is_sample: bool,
    review: WeeklyReview | None,
    local_root: str | None,
    token: str | None,
    month: str,
) -> tuple[list[ActOnRow], str]:
    """Ledger rows for the owner on a real book; else the in-memory preview."""
    ex = _explainers()
    if not is_sample and owner_view_allowed():
        items = load_open_items(local_root, month, token=token)
        if items is not None:
            voided = load_voided_keys(local_root, token)
            return act_on_rows(items, voided, True, ex), MODE_LEDGER
    preview = [dict(r) for r in review.preview_advice] if review else []
    mode = MODE_SAMPLE if is_sample else MODE_PREVIEW
    return act_on_rows(preview, set(), False, ex), mode


def render_act_on(rows: list[ActOnRow], mode: str) -> None:
    """Compact list: headline, a why expander, routes indented underneath."""
    st.caption(mode)
    if not rows:
        st.caption("Nothing to act on this week.")
        return
    for row in rows:
        st.markdown(f"**{row.headline}**")
        for route in row.routes:
            st.markdown(f"&nbsp;&nbsp;&nbsp;&nbsp;{route}")
        with st.expander("Why"):
            st.write(row.why)
            if row.explainer:
                st.caption(row.explainer)


def render_advisor_from_environment() -> None:
    """Thin wrapper kept until Home calls resolve_act_on/render_act_on directly."""
    if not owner_view_allowed(is_local_runtime, _owner_mode_secret):
        st.subheader("Advisor")
        st.caption(OWNER_ONLY_CAPTION)
        return
    root = resolve_ledger_root()
    local = root if (Path(root) / "advice.jsonl").is_file() else None
    rows, mode = resolve_act_on(
        False, None, local, _secret_token(), date.today().isoformat()[:7]
    )
    st.subheader("Advisor")
    render_act_on(rows, mode)
