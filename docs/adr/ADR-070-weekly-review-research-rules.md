# ADR-070: Weekly review research rules (one rule system, stake ranking)

**Status:** Accepted, LOCKED
**Date:** 2026-12-13
**Rules version:** `research-v1`
**Related:** ADR-069 (position advisor rules), ADR-068 (track record scoring rules), ADR-046 (trend-rule backtest)

## Context

The 2026-12-13 site audit found three separate verdict systems on the owner's pages: the concentration rules of the advisor (ADR-069), the trend rule in `domain/discipline.grade_position` (TRIM, REDUCE, REVIEW, HOLD), and sell-side risk flags. They could disagree about the same holding on the same screen, and two of them could say "trim" without any limit being breached. The weekly review page needs one answer to "what do I act on" and a defensible answer to "which holdings do I look into". This ADR fixes both before the first weekly review is shown, so the rules cannot be fitted to outcomes. It describes the code as shipped in `domain/stake.py`.

## Rules (immutable; a change requires a new ADR and a new rules version)

### One rule system

Only concentration (ADR-069) produces trim or sell actions. Nothing else on Home or My Portfolio may be worded as a trim, sell or reduce verdict.

### Trend rule demoted to an input

The trend rule (`domain/discipline.grade_position`) is no longer a verdict. It never appears as TRIM, REDUCE or REVIEW on Home or My Portfolio. The stake ranking does not call `grade_position`: its `below_trend` signal is the plain 200-day test from `domain.trend_rules` (last close below the 200-day SMA of closes), shown on a holding's card as "below its 200-day trend".

One place still uses the trend rule's grades: the advisor's glide queue (ADR-069) picks its candidates from holdings the trend rule flags (TRIM, REDUCE or REVIEW). Glide rows stay in Act on, but their text never shows the trend verdict. This is a disclosed limitation: glide selection is trend-based, not concentration-based.

### Stake formula

```
signal_strength = 1.0 + 1.0·below_trend + 1.0·disposition + 1.0·flow_deteriorating + 0.5·revisions_down + 0.5·earnings_this_week + 1.0·near_limit
stake = weight × signal_strength
```

| Term | Meaning |
|---|---|
| `weight` | Fraction of the book (0..1), by ticker across accounts, as in ADR-069 |
| `below_trend` | The last close is below the 200-day SMA of closes (`domain.trend_rules.sma` / `above_trend`); None with fewer than 200 closes. Not `grade_position` |
| `disposition` | `below_trend` AND unrealized < 0. Unrealized is in CAD: market value (shares × last close × spot USDCAD for USD names, 1.0 for CAD names) over CAD cost, minus 1. None when either input is None |
| `flow_deteriorating` | Money flow facts for the holding are deteriorating |
| `revisions_down` | Analyst estimate revisions are downward |
| `earnings_this_week` | Earnings are due within the review week |
| `near_limit` | The holding, or its sector, has a trim or stop_adding item in the advisor's preview run (ADR-069 limits) |

Each signal counts as 1 (or its weight above) when True, and 0 when False or None. The 5 holdings to "look into" are the top 5 by stake, sorted by stake descending, then weight descending, then ticker ascending. Holdings with `weight <= 0` are excluded. The output is deterministic: no randomness, a stable sort key.

### Missing data

A missing fact is `None`. It adds 0 to signal strength and renders as "data unavailable". It is never a flag and never a reason to rank a holding higher or lower than a clean fact would.

### Weights are fixed

The signal weights and the base of 1.0 change only by amendment to this ADR, never by tuning against outcomes. No AI output changes a rule or a ranking.

### Correlation clusters

`CLUSTER_MIN_CORR = 0.6`: holdings are grouped by average-linkage clustering on daily returns (distance = 1 - correlation), merging while the average distance is at most 0.4. Returns use only dates common to all tickers; a holding with too little history or a constant series stands alone.

### Money-flow thresholds

A flag fires only when the value is strictly beyond the threshold; exactly at it does not fire. A missing input never fires. `flow_deteriorating` is `None` only when every input is missing.

| Fact | Units | Fires when |
|------|-------|------------|
| `inst_top_holders_change_pct` (share-weighted mean change of top holders, last filing) | percent points | `< -2.0` |
| `short_change_pct` (shares short vs prior month, minus 1) with `short_pct_float` | fractions | `short_change_pct > 0.15` and `short_pct_float >= 0.03` |
| relative accumulation (stock up/down volume ratio over sector's, 63 returns) | ratio | `< 0.85` |
| `eps_revision_30d_pct` (revisions down) | percent points | `< -1.0` |
| `next_earnings` (earnings this week) | days from as-of | `abs(diff) <= 7` |

### Scoring of leans, ideas and sources

Reserved: lands in P2b-2 before the first lean is logged.

## Consequences

Ranking weights position size first: a large, quiet position can outrank a small position that trips every signal, because the stake is a product. That is deliberate. The owner's money is at risk where the weight is. The signals reorder holdings of similar size. Known limits: the signal weights are judgement, not fitted; they are fixed here so the later track record can test them honestly. The trend rule loses its verdict status, so a holding in a broken trend and under every limit shows only as a research fact until concentration or the owner's own review acts on it.
