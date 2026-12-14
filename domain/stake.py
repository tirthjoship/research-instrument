"""Stake ranking: which holdings deserve a look this week (ADR-070).

stake = weight x signal_strength. A missing fact (None) adds nothing. Pure and
deterministic; ties break by weight (larger first), then ticker.
"""

from dataclasses import dataclass

STAKE_RULES_VERSION = "research-v1"

_BASE = 1.0
_W_TREND = 1.0
_W_DISPOSITION = 1.0
_W_FLOW = 1.0
_W_REVISIONS = 0.5
_W_EARNINGS = 0.5
_W_LIMIT = 1.0


@dataclass(frozen=True)
class HoldingSignals:
    """Per-holding inputs. weight is a fraction of the book (0..1)."""

    ticker: str
    weight: float
    below_trend: bool | None
    disposition: bool | None
    flow_deteriorating: bool | None
    revisions_down: bool | None
    earnings_this_week: bool | None
    near_limit: bool


def signal_strength(s: HoldingSignals) -> float:
    """1.0 plus the weighted signals that are True; None counts as 0."""
    return (
        _BASE
        + _W_TREND * bool(s.below_trend)
        + _W_DISPOSITION * bool(s.disposition)
        + _W_FLOW * bool(s.flow_deteriorating)
        + _W_REVISIONS * bool(s.revisions_down)
        + _W_EARNINGS * bool(s.earnings_this_week)
        + _W_LIMIT * bool(s.near_limit)
    )


def stake(s: HoldingSignals) -> float:
    """Weight times signal strength."""
    return s.weight * signal_strength(s)


def rank_look_into(
    signals: list[HoldingSignals], n: int = 5
) -> list[tuple[str, float]]:
    """Top n (ticker, stake): stake desc, then weight desc, then ticker asc.

    Holdings with weight <= 0 are excluded.
    """
    held = [s for s in signals if s.weight > 0]
    held.sort(key=lambda s: (-stake(s), -s.weight, s.ticker))
    return [(s.ticker, stake(s)) for s in held[: max(n, 0)]]
