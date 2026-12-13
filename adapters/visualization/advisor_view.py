"""Advisor section for the weekly brief tab: reads the private ledger's advice.

Owner-only: the section reads the ledger only on a local runtime or when the
deploy sets the ADVISOR_OWNER_MODE secret to "1". A hosted app without that
secret never shows the owner's holdings, whoever passes the app password.
Data stays in memory only; nothing is written to disk on the host.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import streamlit as st

from application.advise_use_case import load_explainers
from application.advisor_ledger import open_advice, resolve_ledger_root
from application.runtime_guard import is_local_runtime

_KIND_ORDER = ("trim", "route", "glide", "stop_adding", "review")
_KIND_LABELS = {
    "trim": "Trim",
    "route": "Route",
    "glide": "Glide",
    "stop_adding": "Stop adding",
    "review": "Review",
}
FetchFn = Callable[[str, dict[str, str]], str]
OWNER_ONLY_CAPTION = "Private ledger not connected (owner-only)"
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


def advisor_rows(
    items: list[dict[str, Any]], explainers: dict[str, Any]
) -> list[dict[str, str]]:
    order = {k: i for i, k in enumerate(_KIND_ORDER)}
    ranked = sorted(items, key=lambda r: order.get(str(r.get("kind")), len(order)))
    out: list[dict[str, str]] = []
    for r in ranked:
        key = str(r.get("explainer") or "")
        title = str(explainers.get(key, {}).get("title") or key)
        kind = str(r.get("kind", ""))
        out.append(
            {
                "Action": _KIND_LABELS.get(kind, kind),
                "Ticker": str(r.get("ticker") or ""),
                "Account": str(r.get("account_type") or ""),
                "Shares": _fmt_shares(r.get("shares")),
                "CAD": _fmt_cad(r.get("amount_cad")),
                "Why": str(r.get("reason") or ""),
                "Learn": title,
            }
        )
    return out


def open_item_rows(items: list[dict[str, Any]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for r in items:
        kind = str(r.get("kind", ""))
        out.append(
            {
                "Action": _KIND_LABELS.get(kind, kind),
                "Ticker": str(r.get("ticker") or ""),
                "Account": str(r.get("account_type") or ""),
                "Issued": str(r.get("as_of") or ""),
                "Key": str(r.get("key") or ""),
            }
        )
    return out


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


def render_advisor_section(
    items: list[dict[str, Any]] | None,
    explainers: dict[str, Any] | None = None,
    open_items: list[dict[str, Any]] | None = None,
) -> None:
    st.subheader("Advisor")
    if items is None:
        st.caption("Private ledger not connected")
        return
    st.caption(summary_line(items))
    ex = explainers or {}
    if items:
        st.dataframe(advisor_rows(items, ex), hide_index=True, use_container_width=True)
    if open_items:
        st.caption("Open items (waiting for a decision)")
        st.dataframe(
            open_item_rows(open_items), hide_index=True, use_container_width=True
        )
    if not items:
        return
    used = list(dict.fromkeys(str(r.get("explainer")) for r in items))
    for key in used:
        info = ex.get(key)
        if not info:
            continue
        with st.expander(str(info.get("title", key))):
            st.write(str(info.get("what", "")))
            st.caption(str(info.get("evidence", "")))
            for src in info.get("sources", []) or []:
                st.caption(str(src))
            st.write(str(info.get("typical_action", "")))


def render_advisor_from_environment() -> None:
    """Resolve the ledger (local first, else hosted token) and render.

    Reads nothing unless owner_view_allowed(); the default hosted app shows a
    placeholder instead of the owner's book.
    """
    if not owner_view_allowed(is_local_runtime, _owner_mode_secret):
        st.subheader("Advisor")
        st.caption(OWNER_ONLY_CAPTION)
        return
    root = resolve_ledger_root()
    local = root if (Path(root) / "advice.jsonl").is_file() else None
    token = _secret_token()
    items = load_latest_advice(local, token=token)
    open_items = load_open_items(local, date.today().isoformat()[:7], token=token)
    try:
        explainers = load_explainers()
    except Exception:  # noqa: BLE001 - explainers are optional decoration
        explainers = {}
    render_advisor_section(items, explainers, open_items)
