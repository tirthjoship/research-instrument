"""Advisor section for the weekly brief tab: reads the private ledger's advice.

Owner-only: the section reads the ledger only on a local runtime or when the
deploy sets the ADVISOR_OWNER_MODE secret to "1". A hosted app without that
secret never shows the owner's holdings, whoever passes the app password.
Data stays in memory only; nothing is written to disk on the host.
"""

from __future__ import annotations

import html
import json
import logging
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import streamlit as st

from application.advise_use_case import load_explainers
from application.advisor_ledger import open_advice, resolve_ledger_root, route_subject
from application.runtime_guard import is_local_runtime
from domain.advisor import SECTOR_HARD, SECTOR_SOFT, STOCK_HARD, STOCK_SOFT

_KIND_ORDER = ("trim", "route", "glide", "stop_adding", "review")
# Ruling R10: Act on shows only rule actions. Routes nest under their trims;
# trend-derived "review" flags never appear (only concentration acts).
_ACT_ON_KINDS = frozenset({"trim", "stop_adding", "glide"})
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


def ledger_source() -> tuple[str | None, str | None]:
    """(local ledger root, remote token) for the owner; (None, None) otherwise.

    The local root is used only when it holds an ``advice.jsonl``.
    """
    if not owner_view_allowed(is_local_runtime, _owner_mode_secret):
        return None, None
    root = resolve_ledger_root()
    local = root if (Path(root) / "advice.jsonl").is_file() else None
    return local, _secret_token()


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
    # Fractions of the book: the subject's weight and the ADR-069 limits that
    # apply to it (stock 10/20%, sector 20/35%). None when the reason has no weight.
    weight: float | None = None
    soft: float | None = None
    hard: float | None = None
    scope: str = ""  # what the weight measures: the stock or its sector


_WEIGHT = re.compile(r"(\d+(?:\.\d+)?)% of the book")
_SUBJECT_WEIGHT = re.compile(r"^(.+?) is (\d+(?:\.\d+)?)% of the book")
_MOONSHOT_CAP = re.compile(r"moonshot name max (\d+(?:\.\d+)?)%")
_NAMED_LIMIT = re.compile(r"\((?:soft|hard) limit \d+(?:\.\d+)?%\)")
# Trend-verdict tokens the advisor embeds in reasons, e.g. "NVDA (REVIEW)" or
# "(REVIEW/TRIM)". Only concentration acts, so Act on never shows them (R10a).
_VERDICT_TOKEN = re.compile(
    r"\s*\((?:TRIM|REDUCE|REVIEW|HOLD|ADD_OK)(?:/(?:TRIM|REDUCE|REVIEW|HOLD|ADD_OK))*\)"
)


def strip_verdict_tokens(text: str) -> str:
    """Drop parenthesised trend verdicts such as "(TRIM)" from shown text."""
    return _VERDICT_TOKEN.sub("", text)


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
    if kind == "glide":
        tier = item.get("tier")
        sector = item.get("sector")
        if tier:
            what = f"{tier} tier above target"
        elif sector:
            what = f"{sector}, a candidate to fund Core while it is below target"
        else:
            what = "a candidate to fund Core while it is below target"
        return f"Glide {name}: {what}{_money(item)}"
    return f"{_KIND_LABELS.get(kind, kind)} {name}".strip()


def _limits(
    item: dict[str, Any],
) -> tuple[float | None, float | None, float | None, str]:
    """(weight, soft, hard, scope) from the reason, using the limit the reason
    itself names: the moonshot cap (no soft limit), sector limits when the
    subject is the item's sector, stock limits when it names a soft/hard limit.
    Anything else draws no bar rather than a guessed one."""
    reason = str(item.get("reason") or "")
    m = _SUBJECT_WEIGHT.match(reason)
    if m is None:
        return None, None, None, ""
    subject, weight = m.group(1), round(float(m.group(2)) / 100, 4)
    cap = _MOONSHOT_CAP.search(reason)
    if cap:
        return weight, None, round(float(cap.group(1)) / 100, 4), subject
    if not _NAMED_LIMIT.search(reason):
        return None, None, None, ""
    if item.get("sector") and subject == item.get("sector"):
        return weight, SECTOR_SOFT, SECTOR_HARD, subject
    return weight, STOCK_SOFT, STOCK_HARD, subject


def _html_escape(text: str) -> str:
    return html.escape(text)


def limit_bar_html(row: ActOnRow) -> str:
    """The subject's weight against its limits: label above, bar, ticks below."""
    if row.weight is None or row.hard is None:
        return ""
    scale = max(row.weight, row.hard) * 1.15
    w = row.weight / scale * 100
    over_soft = row.soft is not None and row.weight >= row.soft
    colour = (
        "#dc3c3d" if row.weight > row.hard else "#fbb315" if over_soft else "#257de0"
    )

    def tick(limit: float, name: str) -> str:
        left = limit / scale * 100
        return (
            f'<span style="position:absolute;left:{left:.1f}%;top:13px;height:16px;'
            f'border-left:2px solid #14181F"></span>'
            f'<span style="position:absolute;left:{left:.1f}%;top:31px;'
            f"transform:translateX(-50%);font-size:10px;color:#5b7178;"
            f'white-space:nowrap">{name} {limit:.0%}</span>'
        )

    ticks = (
        tick(row.hard, "max")
        if row.soft is None
        else tick(row.soft, "soft") + tick(row.hard, "hard")
    )
    label = f"{_html_escape(row.scope)} {row.weight:.1%} of book"
    return (
        f'<div data-chart="limit" title="{label}" '
        f'style="position:relative;height:46px;max-width:420px;margin:2px 0 4px">'
        f'<span style="position:absolute;left:0;top:0;font-size:10.5px;'
        f'color:#14181F;font-weight:600">{label}</span>'
        f'<div style="position:absolute;top:16px;left:0;right:0;height:10px;'
        f'background:#eef3f4;border-radius:4px"></div>'
        f'<div style="position:absolute;top:16px;left:0;width:{w:.1f}%;height:10px;'
        f'background:{colour};border-radius:4px"></div>'
        f"{ticks}</div>"
    )


def act_on_rows(
    items: list[dict[str, Any]],
    voided: set[str],
    logged: bool,
    explainers: dict[str, Any] | None = None,
) -> list[ActOnRow]:
    """Act-on rows: trim / stop_adding / glide only; voided items and their
    routes hidden, routes nested under their trims, no key text."""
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
        (r for r in live if r.get("kind") in _ACT_ON_KINDS),
        key=lambda r: order[str(r["kind"])],
    )
    out: list[ActOnRow] = []
    for r in body:
        info = ex.get(str(r.get("explainer") or ""), {})
        lim = _limits(r)
        out.append(
            ActOnRow(
                headline=_headline(r),
                why=strip_verdict_tokens(str(r.get("reason") or "")),
                explainer=strip_verdict_tokens(
                    str(info.get("what", "")) if isinstance(info, dict) else ""
                ),
                routes=tuple(routes.get(str(r.get("key")), [])),
                logged=logged,
                kind=str(r["kind"]),
                weight=lim[0],
                soft=lim[1],
                hard=lim[2],
                scope=lim[3],
            )
        )
    return out


def act_on_count(rows: list[ActOnRow]) -> int:
    """Rows Act on lists: trims, stop-adding and glide (ruling R10a)."""
    return sum(1 for r in rows if r.kind in _ACT_ON_KINDS)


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
        bar = limit_bar_html(row)
        if bar:
            st.markdown(bar, unsafe_allow_html=True)
        for route in row.routes:
            st.markdown(f"&nbsp;&nbsp;&nbsp;&nbsp;{route}")
        with st.expander("Why"):
            st.write(row.why)
            if row.explainer:
                st.caption(row.explainer)
