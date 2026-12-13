"""Quarterly tier review and decision scoring (pure, stdlib only).

Spec: docs/superpowers/specs/2026-12-13-position-advisor-core-design.md section 2.7.
"""

from __future__ import annotations

from datetime import date

from domain.advisor import MOONSHOT_MAX, TIER_TARGETS, Tier
from domain.bootstrap import moving_block_bootstrap

SWAP_COST = 0.0020  # 10 bps per side on both legs of a sale -> VOO swap
HORIZONS: tuple[int, ...] = (21, 63)  # scoring horizons in sessions
REVIEW_STEP = 0.10
MIN_QUARTERS_TO_REGAIN = 2

_REVIEWED: tuple[Tier, ...] = (Tier.DYNAMIC, Tier.MOONSHOT)


def review_tiers(
    excess: dict[Tier, list[float]],
    quarters: dict[Tier, int],
    current: dict[Tier, float],
) -> dict[Tier, float]:
    """Return new tier shares after a quarterly review (sums to the input total).

    A reviewed tier (dynamic, moonshot) with a negative mean excess return gives
    REVIEW_STEP (bounded by its share) to core. A tier with at least
    MIN_QUARTERS_TO_REGAIN quarters of history and a bootstrap CI low above zero
    takes back up to REVIEW_STEP from core, never above its starting target
    (moonshot also never above MOONSHOT_MAX) and never pushing core below its
    target.
    """
    new = dict(current)
    for tier in _REVIEWED:
        series = excess.get(tier, [])
        if not series:
            continue
        mean = sum(series) / len(series)
        if mean < 0:
            move = min(REVIEW_STEP, new[tier])
            new[tier] -= move
            new[Tier.CORE] += move
            continue
        if quarters.get(tier, 0) < MIN_QUARTERS_TO_REGAIN:
            continue
        ci_low = moving_block_bootstrap(series)["ci_low"]
        if not isinstance(ci_low, float) or ci_low <= 0:
            continue
        cap = TIER_TARGETS[tier]
        if tier is Tier.MOONSHOT:
            cap = min(cap, MOONSHOT_MAX)
        core_room = max(0.0, new[Tier.CORE] - TIER_TARGETS[Tier.CORE])
        move = max(0.0, min(REVIEW_STEP, cap - new[tier], core_room))
        new[tier] += move
        new[Tier.CORE] -= move
    return new


def decision_excess(sold: bool, stock_ret: float, voo_ret: float) -> float:
    """Counterfactual excess return of the owner's decision.

    Sold: proceeds went to the core ETF, so excess is core minus stock, less
    SWAP_COST. Kept: excess is stock minus core.
    """
    if sold:
        return voo_ret - stock_ret - SWAP_COST
    return stock_ret - voo_ret


def quarter_key(d: date) -> str:
    return f"{d.year}Q{(d.month - 1) // 3 + 1}"


def quarter_start(d: date) -> date:
    return date(d.year, 3 * ((d.month - 1) // 3) + 1, 1)
