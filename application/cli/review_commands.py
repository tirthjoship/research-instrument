"""weekly-review: build weekly_review.json (research facts, clusters, Look into)."""

from __future__ import annotations

import json
import tempfile
import time
from datetime import date
from pathlib import Path

import click

from application.advise_use_case import AdviseUseCase
from application.advisor_inputs import (
    holdings_date,
    load_cash,
    load_export_cash,
    merge_cash,
)
from application.advisor_ledger import AdvisorLedger
from application.holdings_reader import read_holdings
from application.weekly_review_use_case import WeeklyReviewUseCase, review_to_dict

from ._cli_group import cli
from .advisor_commands import _advise_use_case as _build_advise

BARS_CACHE = Path("data/cache/daily_bars")
SECTOR_CACHE = "data/cache/sector_map.json"


def _advise_use_case(ledger: AdvisorLedger) -> AdviseUseCase:
    return _build_advise(ledger)


def _review_use_case() -> WeeklyReviewUseCase:
    from adapters.data.daily_bars_adapter import YFinanceDailyBarsAdapter
    from adapters.data.flow_facts_adapter import YFinanceFlowFactsAdapter

    return WeeklyReviewUseCase(
        YFinanceDailyBarsAdapter(cache_dir=BARS_CACHE), YFinanceFlowFactsAdapter()
    )


def _sectors(tickers: list[str]) -> dict[str, str]:
    from adapters.data.sector_provider import SectorProvider

    provider = SectorProvider(cache_path=SECTOR_CACHE)
    return {t: provider.sector(t) or "Unknown" for t in tickers}


@cli.command("weekly-review")
@click.option("--holdings", required=True, help="Broker CSV")
@click.option("--cash", default=None, help="Optional cash.yml overriding export cash")
@click.option(
    "--brief-summary", default=None, help="brief_summary.json (regime, ideas)"
)
@click.option("--out", required=True, help="Output weekly_review.json path")
@click.option("--as-of", default=None, help="YYYY-MM-DD; overrides today")
def weekly_review(
    holdings: str,
    cash: str | None,
    brief_summary: str | None,
    out: str,
    as_of: str | None,
) -> None:
    """Build the weekly review JSON. Prints counts only, never holding values."""
    t0 = time.perf_counter()
    try:
        today = date.fromisoformat(as_of) if as_of else date.today()
    except ValueError:
        raise click.ClickException(
            f"--as-of must be YYYY-MM-DD, got {as_of!r}"
        ) from None
    rows = read_holdings(holdings)
    if not rows:
        raise click.ClickException(f"no holdings found at {holdings}")
    cash_rows = merge_cash(load_export_cash(holdings), load_cash(cash) if cash else [])
    # Preview advice only: a throwaway ledger so nothing is persisted.
    with tempfile.TemporaryDirectory() as tmp:
        report = _advise_use_case(AdvisorLedger(tmp)).run(
            holdings=rows,
            cash=cash_rows,
            overrides={},
            as_of=today,
            holdings_on=holdings_date(holdings, as_of),
        )
    weights = dict(report.ticker_weights)
    # cost_basis is "book value (cad)": comparable with a close only when the
    # ticker trades in CAD, so other currencies get no unrealized figure.
    positions: dict[str, tuple[float, float]] = {}
    for h in rows:
        if h.ticker in weights and h.currency == "CAD":
            sh, cb = positions.get(h.ticker, (0.0, 0.0))
            positions[h.ticker] = (sh + h.shares, cb + h.cost_basis)
    regime, candidates = "unknown", []
    if brief_summary:
        brief = json.loads(Path(brief_summary).read_text())
        regime = str(brief.get("regime", "unknown"))
        candidates = list(brief.get("candidates", []))
    review = _review_use_case().run(
        weights=weights,
        sectors=_sectors(sorted(weights)),
        positions=positions,
        preview_advice=list(report.items),
        screen_candidates=candidates,
        regime=regime,
        as_of=today,
    )
    dest = Path(out)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(review_to_dict(review), sort_keys=True, indent=2) + "\n")
    click.echo(
        f"review: {len(review.holdings)} holdings, {len(review.data_gaps)} data gaps, "
        f"{time.perf_counter() - t0:.1f}s"
    )
