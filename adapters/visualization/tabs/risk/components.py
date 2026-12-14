"""Header, banner, nav, vitals, dials."""

from __future__ import annotations

from typing import Any

from adapters.visualization.components.tooltip import tooltip

from ._theme import *  # noqa: F403, F405


def _header() -> str:
    return (
        '<div class="eyebrow" style="font-family:\'IBM Plex Mono\',monospace;'
        "font-size:11px;letter-spacing:.2em;text-transform:uppercase;"
        f'color:{_PETROL};margin-bottom:8px">Portfolio Risk · full methodology</div>'
        '<h1 class="ri-h1">Where your book <em>stands</em></h1>'
        '<div class="adr" style="font-family:\'IBM Plex Mono\',monospace;'
        "font-size:10px;letter-spacing:.12em;"
        f'color:{_FAINT};text-transform:uppercase;margin:6px 0 16px">'
        "heuristic surfacing dials &nbsp;&middot;&nbsp; not validated edges</div>"
    )


def _status_banner(flags: list[str]) -> str:
    n = len(flags)
    if n == 0:
        css_class = "risk-status ok"
        icon = "&#10003;"
        label = "All clear"
        headline = "All clear &#8212; nothing crossing a line"
        detail = (
            "All defined risk lines are within threshold. "
            "Your risk character is your choice &#8212; nothing here is &#8220;good&#8221; or &#8220;bad&#8221;."
        )
    else:
        css_class = "risk-status"
        icon = str(n)
        label = "Needs a look"
        _tip = tooltip("Risk line", "ⓘ")
        if n == 1:
            headline = f"1 of your risk line {_tip} is crossed"
        else:
            headline = f"{n} of your risk lines {_tip} are crossed"
        # Build dynamic flag list (no forbidden words)
        _shorts = [_flag_short(f) for f in flags]
        if n == 1:
            _flag_copy = f"One defined line tripped: <b>{_shorts[0]}</b>. Confirm it is intentional."
        elif n == 2:
            _flag_copy = (
                f"Two defined lines tripped: <b>{_shorts[0]}</b> and an"
                f" <b>{_shorts[1]}</b>. Confirm both are intentional."
            )
        else:
            _joined = (
                ", ".join(f"<b>{s}</b>" for s in _shorts[:-1])
                + f" and <b>{_shorts[-1]}</b>"
            )
            _flag_copy = (
                f"{n} defined lines tripped: {_joined}. Confirm all are intentional."
            )
        detail = (
            "Your risk <i>character</i> is your choice &#8212; nothing here is &#8220;good&#8221; or &#8220;bad&#8221;. "
            + _flag_copy
        )

    return (
        f'<div class="{css_class}">'
        f'<div class="risk-big" style="width:46px;height:46px;border-radius:12px;'
        "flex-shrink:0;display:flex;align-items:center;justify-content:center;"
        f"font-family:'Fraunces',serif;font-weight:900;font-size:22px;"
        f'background:{"var(--risk-ok,#15803d)" if n==0 else "var(--risk-amber,#b45309)"};'
        f'color:#fff">{icon}</div>'
        '<div class="risk-st" style="flex:1">'
        f'<div class="risk-sk" style="font-family:\'IBM Plex Mono\',monospace;'
        "font-size:10px;letter-spacing:.12em;text-transform:uppercase;"
        f'color:{"var(--risk-ok,#15803d)" if n==0 else "var(--risk-amber,#b45309)"};'
        f'font-weight:600">{label}</div>'
        f'<div class="risk-sv" style="font-family:\'Fraunces\',serif;font-size:18px;'
        f'font-weight:700;line-height:1.3;margin-top:2px">{headline}</div>'
        f'<div class="risk-ss" style="font-size:12px;color:var(--risk-mut,#5b7178);'
        f'margin-top:3px;line-height:1.45">{detail}</div>'
        "</div>"
        '<div class="risk-meas" style="font-family:\'IBM Plex Mono\',monospace;'
        f"font-size:9px;color:{_FAINT};letter-spacing:.06em;text-align:right;"
        'flex-shrink:0;line-height:1.6">'
        "MEASURED VS<br>&middot;&nbsp;THE MARKET (&beta;=1.0)"
        "<br>&middot;&nbsp;YOUR RISK LINES"
        "<br>&middot;&nbsp;LAST WEEK</div>"
        "</div>"
    )


def _flag_short(flag: str) -> str:
    """Short plain-text description of a flag (no forbidden words)."""
    _MAP = {
        "SYSTEMATIC_DOMINANT": "concentration over 60%",
        "FACTOR_DOMINANCE": "factor dominance",
        "DRIFT": "upward drift",
    }
    return _MAP.get(flag, flag.lower().replace("_", " "))


def _line_bar(value: float, line: float, over: bool) -> str:
    """Slim 0-100% track with a tick at the line; the fill turns amber past it."""
    fill = _AMBER if over else "#9AA0A8"
    pct = max(0.0, min(value, 1.0)) * 100
    return (
        '<div class="risk-line-bar" style="position:relative;height:6px;'
        'background:#EEF0F2;border-radius:3px;margin:6px 0 4px">'
        f'<div style="width:{pct:.0f}%;height:100%;background:{fill};'
        'border-radius:3px"></div>'
        f'<div style="position:absolute;left:{line * 100:.0f}%;top:-3px;'
        'width:2px;height:12px;background:#33363B"></div>'
        "</div>"
    )


def _vitals(macro: dict[str, Any]) -> str:
    """Five vital-sign cards: ENB, Net beta, Downside beta, Systematic share, Div ratio."""
    betas: dict[str, float] = macro.get("net_beta_by_factor", {})
    spy_beta = betas.get("SPY")
    sys_share = float(macro.get("systematic_share", 0.0))
    sys_share_adj = float(macro.get("systematic_share_adj", sys_share))
    sys_ci: list[float] = macro.get("systematic_share_ci") or []
    enb = macro.get("enb")
    downside_beta = macro.get("downside_beta")
    div_ratio = macro.get("diversification_ratio")
    total_h = macro.get("total_holdings", "?")

    # Determine amber/grey flags
    sys_over = sys_share >= 0.60

    cards = []

    # ENB
    if enb is not None:
        enb_color = "amber" if float(enb) < 4.0 else "grey"
        cards.append(
            f'<div class="risk-vit {enb_color}">'
            f'<div class="risk-vk">{tooltip("Effective bets")}</div>'
            f'<div class="risk-vv">{enb:.1f}<small> / {total_h}</small></div>'
            f'<div class="risk-vs">{total_h} names, ~{enb:.0f} independent bets</div>'
            + _metric_evidence("enb")
            + "</div>"
        )
    else:
        cards.append(
            f'<div class="risk-vit grey">'
            f'<div class="risk-vk">{tooltip("Effective bets")}</div>'
            f'<div class="risk-vv" style="font-size:14px;color:{_FAINT}">DATA-GAP</div>'
            f'<div class="risk-vs">run weekly-brief to populate</div>'
            "</div>"
        )

    # Net beta (SPY)
    if spy_beta is not None:
        ci_list: list[float] = macro.get("beta_ci_by_factor", {}).get("SPY") or []
        ci_text = f"±{(ci_list[1]-ci_list[0])/2:.2f}" if len(ci_list) == 2 else ""
        cards.append(
            f'<div class="risk-vit grey">'
            f'<div class="risk-vk">Net beta (SPY){tooltip("Net beta", "ⓘ")}</div>'
            f'<div class="risk-vv">{spy_beta:.2f}<small>&times;</small></div>'
            f'<div class="risk-vs">{ci_text}</div>'
            + _metric_evidence("net_beta")
            + "</div>"
        )

    # Downside beta
    if downside_beta is not None:
        cards.append(
            f'<div class="risk-vit grey">'
            f'<div class="risk-vk">{tooltip("Downside beta")}</div>'
            f'<div class="risk-vv">{float(downside_beta):.2f}<small>&times;</small></div>'
            f'<div class="risk-vs">falls harder than it rises</div>'
            + _metric_evidence("downside_beta")
            + "</div>"
        )

    # Systematic share
    ci_note = ""
    if len(sys_ci) == 2:
        ci_note = f" &plusmn;{(sys_ci[1]-sys_ci[0])/2*100:.0f}"
    sys_card_class = "amber" if sys_over else "grey"
    cards.append(
        f'<div class="risk-vit {sys_card_class}">'
        f'<div class="risk-vk">{tooltip("Systematic share")}</div>'
        f'<div class="risk-vv">{sys_share:.0%}<small>{ci_note}</small></div>'
        + _line_bar(sys_share, 0.60, sys_over)
        + f'<div class="risk-vs">adj. {sys_share_adj:.0%} &middot; line 60%</div>'
        + _metric_evidence("systematic_share")
        + "</div>"
    )

    # Diversification ratio
    if div_ratio is not None:
        cards.append(
            f'<div class="risk-vit grey">'
            f'<div class="risk-vk">{tooltip("Diversification ratio")}</div>'
            f'<div class="risk-vv">{float(div_ratio):.1f}<small>&times;</small></div>'
            f'<div class="risk-vs">low = names co-move</div>'
            + _metric_evidence("diversification_ratio")
            + "</div>"
        )

    return '<div class="risk-vitals">' + "".join(cards) + "</div>"
