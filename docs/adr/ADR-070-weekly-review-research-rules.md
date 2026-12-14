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

The trend rule (`domain/discipline.grade_position`) is no longer a verdict. Its result becomes the `below_trend` signal in the stake ranking and a fact on a holding's card ("below its 200-day trend"). It never appears as TRIM, REDUCE or REVIEW on Home or My Portfolio.

### Stake formula

```
signal_strength = 1.0 + 1.0·below_trend + 1.0·disposition + 1.0·flow_deteriorating + 0.5·revisions_down + 0.5·earnings_this_week + 1.0·near_limit
stake = weight × signal_strength
```

| Term | Meaning |
|---|---|
| `weight` | Fraction of the book (0..1), by ticker across accounts, as in ADR-069 |
| `below_trend` | The trend rule grades the holding below its trend |
| `disposition` | The holding carries the disposition-risk behaviour flag |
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

### Scoring of leans, ideas and sources

Reserved: lands in P2b-2 before the first lean is logged.

## Consequences

Ranking weights position size first: a large, quiet position can outrank a small position that trips every signal, because the stake is a product. That is deliberate. The owner's money is at risk where the weight is. The signals reorder holdings of similar size. Known limits: the signal weights are judgement, not fitted; they are fixed here so the later track record can test them honestly. The trend rule loses its verdict status, so a holding in a broken trend and under every limit shows only as a research fact until concentration or the owner's own review acts on it.
