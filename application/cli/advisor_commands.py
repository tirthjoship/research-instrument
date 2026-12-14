"""Position advisor CLI: advise, advise-decide, advise-void, advise-review, advise-score."""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import date, datetime

import click

from application.advise_use_case import AdviceReport, AdviseUseCase, load_explainers
from application.advisor_inputs import (
    holdings_date,
    load_cash,
    load_export_cash,
    load_tier_overrides,
    merge_cash,
    newest_holdings_file,
)
from application.advisor_ledger import (
    DEFAULT_LEDGER,
    AdvisorLedger,
    resolve_ledger_root,
)
from application.advisor_review import run_quarterly_review, score_decisions_report
from application.holdings_reader import read_holdings
from domain.advisor import TIER_TARGETS, AdviceItem

from ._cli_group import cli

_DEFAULT_LEDGER = DEFAULT_LEDGER
_PRICE_START = datetime(2018, 1, 1)
_SECTIONS = (
    ("trim", "Trims"),
    ("stop_adding", "Stop adding"),
    ("route", "Route proceeds"),
    ("glide", "Glide-path review"),
    ("review", "Review alerts"),
)

PriceFn = Callable[[str], list[tuple[datetime, float]]]


def _ledger_option(f: Callable[..., None]) -> Callable[..., None]:
    f = click.option(
        "--push", is_flag=True, help="Commit and push the ledger (append-only guard)"
    )(f)
    return click.option(
        "--ledger",
        "ledger_path",
        default=resolve_ledger_root,
        show_default=f"env RI_PRIVATE_LEDGER, else {_DEFAULT_LEDGER}",
        help="Private ledger repo root",
    )(f)


def _open_ledger(path: str) -> AdvisorLedger:
    if not os.path.isdir(path):
        raise click.ClickException(
            f"ledger directory not found: {path} (set --ledger or RI_PRIVATE_LEDGER)"
        )
    return AdvisorLedger(path)


def _price_provider() -> PriceFn:
    from application import price_returns as _pr

    cache: dict[str, list[tuple[datetime, float]]] = {}

    def load(ticker: str) -> list[tuple[datetime, float]]:
        if ticker not in cache:
            cache[ticker] = _pr.load_price_series(ticker, _PRICE_START, datetime.now())
        return cache[ticker]

    return load


def _advise_use_case(ledger: AdvisorLedger) -> AdviseUseCase:
    from adapters.data.market_cap_provider import MarketCapProvider
    from adapters.data.sector_provider import SectorProvider
    from application.holdings_risk import HoldingsRiskAssessmentUseCase
    from application.narrator import FakeNarrator

    prices = _price_provider()

    def usdcad() -> float | None:
        series = prices("USDCAD=X")
        return series[-1][1] if series else None

    risk = HoldingsRiskAssessmentUseCase(prices, FakeNarrator(""))
    return AdviseUseCase(risk, SectorProvider(), MarketCapProvider(), ledger, usdcad)


def _fmt_item(item: AdviceItem, titles: dict[str, str]) -> str:
    parts = [f"{item.ticker or item.sector or '-':8}"]
    parts.append(f"{item.account_type or '-':15}")
    parts.append(
        f"{item.shares:>10.4f} sh" if item.shares is not None else f"{'-':>13}"
    )
    parts.append(
        f"{item.amount_cad:>12,.2f} CAD"
        if item.amount_cad is not None
        else f"{'-':>16}"
    )
    line = " ".join(parts)
    title = titles.get(item.explainer, item.explainer)
    line += f"  [{title}]"
    if item.warnings:
        line += f"  warnings: {', '.join(item.warnings)}"
    return line


def _print_report(report: AdviceReport, titles: dict[str, str]) -> None:
    if report.stale:
        click.echo(
            f"*** STALE HOLDINGS: export dated {report.holdings_date}, "
            f"advising as of {report.as_of}. No actions generated. ***"
        )
    click.echo(f"Advice as of {report.as_of} (holdings {report.holdings_date})")
    for kind, heading in _SECTIONS:
        rows = [i for i in report.items if i.kind == kind]
        if not rows:
            continue
        click.echo(f"\n{heading}")
        for item in rows:
            click.echo(f"  {_fmt_item(item, titles)}")
            click.echo(f"      {item.reason}  (key {item.key})")
    known = {k for k, _ in _SECTIONS}
    other = [i for i in report.items if i.kind not in known]
    if other:
        click.echo("\nOther")
        for item in other:
            click.echo(f"  {_fmt_item(item, titles)}")
    if report.open_items:
        click.echo("\nOpen items (waiting for a decision)")
        for o in report.open_items:
            click.echo(
                f"  {o.kind:6} {o.ticker or '-':8} {o.account_type or '-':15} "
                f"issued {o.issued}  (key {o.key})"
            )
    click.echo("\nTier weights vs targets")
    for tier, w in report.tier_weights.items():
        target = report.targets.get(tier, TIER_TARGETS[tier])
        click.echo(f"  {tier.value:9} {w:6.1%}  target {target:.0%}")
    if report.warnings:
        click.echo(f"\nWarnings: {', '.join(report.warnings)}")


@cli.command("advise")
@click.option("--holdings", default=None, help="Broker CSV (default: newest export)")
@click.option(
    "--cash",
    default="data/personal/cash.yml",
    show_default=True,
    help="Optional; overrides the export's cash per account and currency",
)
@click.option("--tiers", default="data/personal/tiers.yml", show_default=True)
@click.option("--as-of", default=None, help="YYYY-MM-DD; overrides today and file date")
@click.option("--whole-shares", is_flag=True, help="Floor share counts to integers")
@_ledger_option
def advise(
    holdings: str | None,
    cash: str,
    tiers: str,
    as_of: str | None,
    whole_shares: bool,
    ledger_path: str,
    push: bool,
) -> None:
    """Weekly advice: concentration limits, routing, glide-path (decision-support)."""
    ledger = _open_ledger(ledger_path)
    try:
        today = date.fromisoformat(as_of) if as_of else date.today()
    except ValueError:
        raise click.ClickException(
            f"--as-of must be YYYY-MM-DD, got {as_of!r}"
        ) from None
    path = holdings or newest_holdings_file()
    rows = read_holdings(path)
    if not rows:
        raise click.ClickException(f"no holdings found at {path}")
    try:
        overrides = load_tier_overrides(tiers)
    except ValueError as e:
        raise click.ClickException(f"{tiers}: {e}") from None
    report = _advise_use_case(ledger).run(
        holdings=rows,
        cash=merge_cash(load_export_cash(path), load_cash(cash)),
        overrides=overrides,
        as_of=today,
        holdings_on=holdings_date(path, as_of),
        fractional=not whole_shares,
    )
    titles = {k: str(v.get("title", k)) for k, v in load_explainers().items()}
    _print_report(report, titles)
    if push and not report.stale:
        ledger.push(f"advice {report.as_of}")
        click.echo("\nLedger pushed.")


@cli.command("advise-decide")
@click.argument("advice_key")
@click.argument("action", type=click.Choice(["accepted", "modified", "declined"]))
@click.option("--shares", type=float, default=None)
@click.option("--note", default="")
@_ledger_option
def advise_decide(
    advice_key: str,
    action: str,
    shares: float | None,
    note: str,
    ledger_path: str,
    push: bool,
) -> None:
    """Record your decision on an advice item."""
    ledger = _open_ledger(ledger_path)
    try:
        ledger.record_decision(advice_key, action, shares, note, date.today())
    except ValueError as e:
        raise click.ClickException(str(e)) from None
    click.echo(f"Recorded {action} for {advice_key}")
    if push:
        ledger.push(f"decision {advice_key}")


@cli.command("advise-void")
@click.argument("advice_key")
@click.option("--reason", required=True, help="Why this advice was issued in error")
@_ledger_option
def advise_void(advice_key: str, reason: str, ledger_path: str, push: bool) -> None:
    """Void an advice item issued in error (kept in the ledger, never scored)."""
    ledger = _open_ledger(ledger_path)
    try:
        rows = ledger.void(advice_key, reason, date.today())
    except ValueError as e:
        raise click.ClickException(str(e)) from None
    for row in rows:
        click.echo(f"Voided {row['advice_key']}")
    if push:
        ledger.push(f"void {advice_key}")


@cli.command("advise-review")
@click.argument("quarter")
@_ledger_option
def advise_review(quarter: str, ledger_path: str, push: bool) -> None:
    """Quarterly tier review (QUARTER like 2026Q3)."""
    ledger = _open_ledger(ledger_path)
    try:
        targets = run_quarterly_review(ledger, _price_provider(), quarter)
    except ValueError as e:
        raise click.ClickException(str(e)) from None
    click.echo(f"Tier targets after {quarter} review")
    for tier, w in targets.items():
        click.echo(f"  {tier:9} {w:.2f}")
    if push:
        ledger.push(f"tier review {quarter}")


@cli.command("advise-score")
@_ledger_option
def advise_score(ledger_path: str, push: bool) -> None:
    """Score engine advice and owner decisions against the counterfactual."""
    ledger = _open_ledger(ledger_path)
    rep = score_decisions_report(ledger, _price_provider(), date.today())
    click.echo(
        f"Scored {rep.written} rows; {rep.skipped} skipped (out of scope); "
        f"{rep.pending_missing_data} pending (missing data)"
    )
    if push:
        ledger.push(f"decision scores {date.today().isoformat()}")
