# ADR-068: Track record scoring rules for the daily screen

**Status:** Accepted, LOCKED
**Date:** 2026-12-13
**Lock date:** 2026-12-15 (snapshots dated on or after this day are "forward"; earlier ones are "backfill")
**Related:** ADR-049 (RESEARCH_ONLY screen), ADR-051 (pre-registration), ADR-064 (forward gate pattern), ADR-067 (portfolio vs SPY backtest)

## Context

The scheduled screen job has committed a ranked snapshot for the US, Canada (TSX 60) and India (NIFTY 50) every weekday since July 2026. Each snapshot was kept for 14 days and then pruned, so no pick was ever scored. Git history still holds every snapshot, and each commit timestamp proves the snapshot existed on the day it claims. This ADR fixes the scoring rules before a single outcome is computed, so the rules cannot be fitted to the result.

## Rules (immutable; a change requires a new ADR and a new rules version)

| Rule | Value |
|---|---|
| Rules version | `ADR-068-v1` |
| Picks | Top 10 candidates by `composite`, per market, per snapshot |
| Point in time guard | A snapshot counts only if its commit date is 0 to 3 days after its `as_of` |
| Entry | First close strictly after `as_of` (the screen runs after the close, so that close is not tradable) |
| Pick horizons | 21 and 63 trading sessions after entry, measured on the pick's own price series |
| Paper portfolio | Equal weight top 10, rebalanced monthly on the first on time snapshot of each calendar month, held until the next month's entry |
| Abstained snapshot | Hold the benchmark for that month (excess before costs is zero) |
| Benchmarks | US: SPY. Canada: XIU.TO. India: NIFTYBEES.NS |
| Costs | 10 bps per side for US and Canada, 30 bps per side for India. Turnover = (names sold + names bought) / 10 |
| Missing prices | A name with no entry price is dropped for that month. A name with no exit price uses its last close before exit |
| Primary statistic | Net monthly excess return vs the benchmark, moving block bootstrap 95% CI (`domain/bootstrap.py`, seed 12345) |
| Display only | Max drawdown (portfolio and benchmark), pick hit rate at 21 and 63 sessions |
| Phases | `backfill` (as_of before 2026-12-15) and `forward`. Backfill results never count toward any promotion gate |
| Records | Append only JSONL in `data/track_record/`. A CI step fails the job if any existing line changes |

## What this ADR does not decide

The paper to real money promotion gate (sample size, CI bar, drawdown bar, multiple testing) is a separate ADR. This ADR only fixes how picks are scored.

## Consequences

Five months of backfill become visible for learning and debugging, clearly labelled. The forward record starts on the lock date and is the only evidence any later gate may use. Known limits: yfinance adjusted closes, survivor tickers only where a name was delisted, and a short backfill window.
