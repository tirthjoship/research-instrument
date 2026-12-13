# ADR-069: Position advisor rules (concentration, tiers, routing, review, scoring)

**Status:** Accepted, LOCKED
**Date:** 2026-12-13
**Rules version:** `advisor-v1`
**Related:** ADR-066 (aggregate holdings by ticker), ADR-068 (track record scoring rules), `docs/superpowers/specs/2026-12-13-position-advisor-core-design.md`

## Context

P2a adds a deterministic weekly advisor for the owner's personal book (TFSA, FHSA, RRSP and one non-registered account, about 95% single stocks). It was designed in the 2026-12-13 grill session. The advisor limits single-stock and sector concentration, steers the book gradually toward a core/satellite shape, and logs every advice item and every owner decision to a private ledger so both can be scored later. This ADR fixes the rules before the first advice is written, so they cannot be fitted to outcomes.

## Rules (immutable; a change requires a new ADR and a new rules version)

### Concentration

| Rule | Value |
|---|---|
| Rules version | `advisor-v1` |
| Book | All accounts aggregated by ticker. The book total includes owner-entered cash (`data/personal/cash.yml`) |
| Single stock soft limit | Weight >= 10%: "stop adding" |
| Single stock hard limit | Weight > 20%: trim one third of the excess above 20% |
| Sector soft limit | GICS sector weight >= 20%: "stop adding" |
| Sector hard limit | Sector weight > 35%: trim one third of the excess above 35%, from the sector's largest names first |
| Exclusions | Funds (ETFs) and sector "Unknown" are excluded from sector limits. Funds raise no single-stock items |
| Sector trim order | Computed after stock-rule trims. A ticker already trimmed by the stock rule is skipped; the remaining excess comes from other names |
| Cadence | At most one trim per ticker per calendar month. An open item (no decision, not closed) blocks re-advising its ticker |
| Trim account order | RRSP, TFSA, FHSA, Non-registered; within that order, the largest holding of the ticker. A trim splits across accounts and never exceeds holdings |
| Non-registered sales | Carry a `superficial_loss_check` warning (the 30-day rule spans accounts and purchase dates are not in the export) |
| Shares | Fractional by default (floor to 4 decimals); `--whole-shares` floors to integers. Zero-share items are dropped |
| Only trim reason | Concentration. Trend breaks, risk-job TRIM verdicts and similar signals surface as REVIEW, never "trim" |

### Tiers

| Rule | Value |
|---|---|
| Targets | Core 30%, Dynamic 50%, Moonshot 20% |
| Moonshot limits | Hard maximum 20% of book; at most 3% of book per moonshot name |
| Classification | Broad-index ETFs on a fixed list (VOO, IVV, SPY, SPLG, VTI, XEQT.TO, VFV.TO, XUS.TO, ZSP.TO, XIU.TO, VEQT.TO, NIFTYBEES.NS) are Core; every other ETF is Dynamic; stocks under US$2B market cap are Moonshot; all other stocks are Dynamic. The owner may override per ticker in `data/personal/tiers.yml` (git-ignored) |
| Membership | Frozen and written to the ledger at each quarter start (first snapshot on the first run) |

### Proceeds routing

Money freed by a sale (trim or owner-decided sale) and idle cash is advised into the tier furthest below target, Core first while Core is under 30%. Proceeds stay in the account where the sale happened. Routing is same-currency only: USD proceeds buy `VOO`, CAD proceeds buy `VFV.TO`. Advice never proposes a currency conversion (Wealthsimple charges about 1.5% on CAD/USD conversion). In TFSA and FHSA the Core buy carries a note that 15% US dividend withholding applies. Pending proceeds of open items are not routed twice.

### Glide-path queue

Each month, up to 2 positions are flagged as candidates to fund the Core. They are chosen from holdings-risk verdicts REVIEW or TRIM, weakest `relative_strength` first (`PositionRisk.relative_strength`). The queue never sells; it opens an owner decision.

### Quarterly tier review

First review at quarter end 2027-03-31. Each tier's cumulative return is scored against VOO net of the ADR-068 cost model. A tier that trails loses 10 percentage points of target share to Core. A tier regains points (up to its starting target) only with at least 2 quarters of data and a moving block bootstrap 95% CI of excess return entirely above 0. Moonshots never exceed 20%. Target changes affect routing only, never forced sells.

### Staleness

Holdings older than 14 days (from the export's `As of` footer, else file mtime; `--as-of` overrides) are labelled STALE. A stale run emits no trim, route or glide items and writes nothing to the ledger.

### Counterfactual scoring

The owner's decision and the engine's recommendation are logged as separate rows and both are scored. Each sale is compared with buying VOO instead: both legs (the sold stock and VOO) are measured in CAD from the decision date at 21 and 63 trading sessions, with ADR-068's 10 bps per side on both legs (0.0020 total per sale-to-VOO swap). Commissions are zero at Wealthsimple; the 10 bps stands in for spread and slippage, so results stay conservative.

### Privacy

Holdings, weights, amounts and decisions are written only to the private ledger repo and git-ignored `data/personal/`. The broker export's `Account Number` column is never read, printed, logged or stored.

## What this ADR does not decide

Research cards, Claude-written content (P2b), strategy contests (P3), and the paper to real money promotion gate (separate ADR).

## Consequences

Advice is reproducible from holdings and prices alone, and every item has a deterministic key (`as_of|kind|ticker or sector|account_type`) so reruns do not duplicate ledger rows. Known limits: purchase dates are unknown so superficial loss cannot be checked automatically; sectors depend on yfinance GICS data; market cap tiers use a cached yfinance value.
