# ADR-069: Position advisor rules (concentration, tiers, routing, review, scoring)

**Status:** Accepted, LOCKED
**Date:** 2026-12-13
**Rules version:** `advisor-v1`
**Related:** ADR-046 (trend-rule backtest), ADR-066 (aggregate holdings by ticker), ADR-068 (track record scoring rules)

## Context

The advisor is a deterministic weekly check of a personal book held across several Canadian registered and taxable accounts. It limits single-stock and sector concentration, moves the book slowly toward a core/satellite mix, and logs every advice item and every owner decision to a private ledger so both can be scored later. This ADR fixes the rules before the first advice is written, so they cannot be fitted to outcomes. It describes the code as shipped in `domain/advisor.py`, `domain/advisor_review.py`, `application/advise_use_case.py`, `application/advisor_ledger.py` and `application/advisor_review.py`.

## Rules (immutable; a change requires a new ADR and a new rules version)

### Book

| Rule | Value |
|---|---|
| Rules version | `advisor-v1` |
| Book | All accounts. Weights are by ticker across accounts. The book total includes owner-entered cash (`data/personal/cash.yml`), converted to CAD |
| Currency of a holding | The export's `Market Price Currency` column; when it is missing, inferred from the ticker suffix (`.TO`, `.V`, `.NE`, `.CN` are CAD; `.NS`, `.BO` are INR; anything else is USD) |
| Unvalued lines | A line without a CAD value (no price or no FX rate) is left out of the book and reported as `no_value:{ticker}:{account}`. Cash without an FX rate is left out and reported as `no_fx_cash:{account}:{currency}` |

### Concentration

| Rule | Value |
|---|---|
| Single stock soft limit | Weight >= 10%: "stop adding" |
| Single stock hard limit | Weight > 20%: trim one third of the excess above 20% |
| Sector soft limit | Sector weight >= 20%: "stop adding" |
| Sector hard limit | Sector weight > 35%: trim one third of the excess above 35%, from the sector's largest names first |
| Exclusions | Funds (ETFs) and sector "Unknown" are excluded from sector limits. Funds raise no single-stock items |
| Sector excess | Computed after this run's stock-rule trims and after open trims issued in earlier runs (not yet decided or seen in holdings): both amounts come off the sector weight first. A ticker trimmed by the stock rule this run, or blocked, is never a sector trim source |
| Blocking | Concentration skips a ticker that has an open trim item (no decision, no closure) or a trim issued in the current calendar month. Nothing else blocks concentration advice |
| Trim account order | RRSP, TFSA, FHSA, Non-registered, then any other account label; labels are matched case-insensitively. Within that order, the largest holding of the ticker first. A trim splits across accounts and never exceeds holdings |
| Taxable sales | A trim from any account other than RRSP, TFSA or FHSA carries a `superficial_loss_check` warning (the 30-day rule spans accounts, and purchase dates are not in the export) |
| Shares | Fractional by default (floor to 4 decimals); `--whole-shares` floors to integers. Zero-share items are dropped |
| Only trim reason | Concentration. Risk verdicts surface as review alerts or glide candidates, never as trims |

### Tiers

| Rule | Value |
|---|---|
| Default targets | Core 30%, Dynamic 50%, Moonshot 20% |
| Effective targets | The `targets` of the latest `tier_reviews` row written on or before the run date (by quarter key); the default targets until the first review. A review or owner decision dated after the run date is ignored. Routing, the glide-path core check and the CLI tier table all use the effective targets |
| Moonshot limits | "Stop adding" when one moonshot name is above 3% of the book, or the moonshot tier is at or above 20% |
| Classification | Broad-index ETFs on a fixed list (VOO, IVV, SPY, SPLG, VTI, XEQT.TO, VFV.TO, XUS.TO, ZSP.TO, XIU.TO, VEQT.TO, NIFTYBEES.NS) are Core; every other ETF is Dynamic; stocks under US$2B market cap are Moonshot; all other stocks are Dynamic. The owner may override per ticker in `data/personal/tiers.yml` (git-ignored). Classification is recomputed on every run |
| Records | Each run's per-ticker tiers are stored in its `book_snapshots` row. `tier_membership` gets one row per quarter (the first run of the quarter) as an audit record only; the review does not read it |

### Proceeds routing

Three kinds of money are routed:

1. Trim proceeds: one route item per trim item, in the trim's account and currency.
2. Owner-accepted glide sales: when a glide item has an `accepted` or `modified` decision, the next advise run routes decision shares times the current CAD value per share of that ticker's line (the first line in trim account order), in that line's account and currency. Each glide item is routed once (route subject `glide:{advice_key}`). A decision without shares is reported as `glide_route_no_shares:{key}`; a ticker no longer held is reported as `glide_route_unpriced:{key}`.
3. Idle cash: one route item per (account, currency) cash balance above zero (route subject `cash:{account}:{currency}`). While an earlier cash route for the same account and currency is still open, the balance is not routed again. Cash is routed net of proceeds that already have an open trim or glide route (or a glide route issued in the same run) for that account and currency, so the same dollars are not routed twice.

Each route goes to the tier furthest below its effective target (ties go to core, then dynamic, then moonshot). The money stays in its account. Routing is same-currency only: USD buys `VOO`, CAD buys `VFV.TO`, and advice never proposes a currency conversion (conversion fees are a real cost on small trades). If the destination is Core and the currency has no core ETF (for example INR), no route item is written and the run reports `no_core_etf:{currency}`. In TFSA and FHSA a USD Core buy carries a note that 15% US dividend withholding applies.

### Review alerts

A ticker whose risk verdict is TRIM or REDUCE (in any account) gets one review alert, unless it is blocked. The explainer is chosen in this order: `winner_past_stop` if any line has that behaviour flag, else `disposition_risk` if any line has that flag, else `trend_break` if any line is REDUCE, else `risk_trim`. The alert text names the verdict in plain words ("sell-side risk flag (TRIM)", "broken trend (REDUCE)") and asks for a review; it never tells the owner to trim.

### Glide-path queue

While Core is below its effective target, up to 2 non-core tickers per calendar month are queued as candidates to fund the Core. Candidates have a TRIM, REDUCE or REVIEW verdict, are ranked by weakest `relative_strength` first (missing values last, then by ticker), and skip blocked tickers. Once a glide item has been written in a month, no further glide items are queued that month. The queue never sells; it opens an owner decision.

A glide item stays open until the end of the month it was issued in. During that month it keeps its ticker out of further review alerts and glide picks; after that month it drops out of the open items and blocks nothing. It never blocks concentration advice.

### Open items and closure

Trim, route and glide items are actionable. An actionable item is open until the owner logs a decision (`accepted`, `modified` or `declined`) or it is closed. A trim is closed when a fresh (non-stale) run sees the quantity of that ticker in that account fall below the quantity recorded with the trim. Open items are listed by the `advise` command and in the app.

### Quarterly tier review

First review after quarter end 2027-03-31. The review uses every `book_snapshots` row from the start of the ledger to the end of the reviewed quarter. For each pair of consecutive snapshots (an interval), each tier's return is the weight-normalised CAD return of its tickers, using the tiers stored in the earlier snapshot of the pair, and its excess is that return minus VOO's CAD return over the same interval. No cost is subtracted from tier excess: tiers are held, not traded, so costs apply only in decision scoring.

- A reviewed tier (Dynamic, Moonshot) trails when the arithmetic mean of its interval excess returns over all intervals since the start is below 0. A trailing tier gives 10 percentage points of target share (bounded by its share) to Core.
- A tier regains up to 10 points from Core only with intervals in at least 2 distinct quarters and a moving block bootstrap 95% CI low of its interval excess above 0. It never goes above its default target, Moonshot never above 20%, and Core never drops below its default target.
- Target changes affect routing and the glide core check only, never forced sells.

### Staleness

Holdings older than 14 days (from the export's `As of` footer, else file mtime; `--as-of` overrides) are labelled STALE. A stale run emits no trim, route or glide items, closes nothing and writes nothing to the ledger.

### Counterfactual scoring

Only trim and glide items are scored. The engine's item and the owner's decision are scored as separate rows. A sale is compared with buying the core ETF in the same currency: a CAD ticker against `VFV.TO`, a USD ticker against `VOO`. INR tickers are skipped. Both legs are measured in CAD from the advice date (engine) or decision date (owner) over 21 and 63 trading sessions. A sale scores core return minus stock return minus 0.0020 (ADR-068's 10 bps per side on both legs of the swap); a kept position scores stock return minus core return. Commissions are assumed to be zero; the 10 bps stands in for spread and slippage.

### Privacy

Holdings, weights, amounts and decisions are written only to the private ledger repo and to git-ignored `data/personal/`. The broker export's `Account Number` column is never read, printed, logged or stored. The app shows the advisor section only on a local runtime or when the owner-only `ADVISOR_OWNER_MODE` secret is `"1"`; a hosted app without that secret never reads the ledger.

## What this ADR does not decide

Research-card evidence for the glide queue, strategy contests, and the gate from paper to real money (separate ADRs).

## Consequences

Advice is reproducible from holdings, prices and the ledger alone. Every item has a deterministic key (`as_of|kind|ticker or sector|account_type`, and `as_of|route|subject` for routes) so reruns do not duplicate ledger rows. Known limits: purchase dates are unknown, so the superficial loss rule cannot be checked automatically; sectors depend on yfinance GICS data; market cap tiers use a cached yfinance value; route items stay open until the owner decides them.

## Amendment 1 (2026-12-13): sector trim cadence and void

Found on the first real run, before any advice was scored.

- **Sector cadence.** A sector with a sector trim that is still open, or that was issued in the current calendar month, gets "stop adding" but no new sector trim until the next month. This matches the stock rule's blocking and the intent of "one third of the excess per month". Before this, an open sector trim was subtracted from the sector weight, and every rerun trimmed the next-largest name in the sector again.
- **Void.** An advice row issued in error is closed with a `void` closure (`advise-void KEY --reason ...`). The row stays in the append-only ledger. A voided row is not an open item, blocks no ticker, sector, glide queue or glide route, and is never scored for the engine or the owner. Voiding a trim also voids its open route. A void needs a reason, and an item that already has a decision or closure can't be voided. Advice keys are reused within a day, so a same-day rerun that re-issues a voided key can't record it; the run warns `voided_key_reissued:KEY` (rerun on a later day).
- **Declined or closed sector trims still count.** A sector trim that was declined, or closed because holdings changed, still blocks new sector trims for the rest of its month; an open sector trim from an earlier month blocks until it is decided.
