"""Track record CLI (ADR-068): update, verify, summary."""

from __future__ import annotations

import os
from datetime import datetime
from typing import Callable

import click

from ._cli_group import cli

_MARKETS = ("us", "ca", "in")
_ROOT = "data/track_record"
_PRICE_START = datetime(2026, 6, 1)


def _cached_loader() -> Callable[[str], list[tuple[datetime, float]]]:
    from application import price_returns as _pr

    cache: dict[str, list[tuple[datetime, float]]] = {}

    def load(ticker: str) -> list[tuple[datetime, float]]:
        if ticker not in cache:
            cache[ticker] = _pr.load_price_series(ticker, _PRICE_START, datetime.now())
        return cache[ticker]

    return load


@cli.command("track-record-update")
@click.option("--repo", default=".", show_default=True)
@click.option("--ref", default="HEAD", show_default=True)
@click.option("--root", default=_ROOT, show_default=True)
@click.option(
    "--market", "markets", multiple=True, type=click.Choice(_MARKETS), default=_MARKETS
)
def track_record_update(
    repo: str, ref: str, root: str, markets: tuple[str, ...]
) -> None:
    """Append new snapshots, pick outcomes and complete months (idempotent)."""
    from application import snapshot_history as _sh
    from application.track_record_store import TrackRecordStore
    from application.track_record_use_case import TrackRecordUseCase

    uc = TrackRecordUseCase(
        TrackRecordStore(root),
        history=lambda m: _sh.load_history(repo, m, ref),
        prices=_cached_loader(),
    )
    for m in markets:
        a = uc.ingest(m)
        b = uc.score_picks(m)
        c = uc.roll_monthly(m)
        click.echo(f"{m}: +{a} snapshots, +{b} pick outcomes, +{c} months")


@cli.command("track-record-verify")
@click.option("--repo", default=".", show_default=True)
@click.option("--ref", default="HEAD", show_default=True)
@click.option("--root", default=_ROOT, show_default=True)
def track_record_verify(repo: str, ref: str, root: str) -> None:
    """Fail if any line committed at REF was changed or removed."""
    from application.track_record_store import (
        FILES,
        TrackRecordStore,
        committed_text,
        verify_append_only,
    )

    store = TrackRecordStore(os.path.join(repo, root))
    bad = []
    for name in FILES:
        old = committed_text(repo, ref, f"{root}/{name}.jsonl")
        p = store.path(name)
        new = p.read_text() if p.exists() else ""
        if not verify_append_only(old, new):
            bad.append(name)
    for name in bad:
        click.echo(f"TAMPER: {name}")
    if bad:
        raise SystemExit(1)
    click.echo("append-only OK")


@cli.command("track-record-summary")
@click.option("--root", default=_ROOT, show_default=True)
def track_record_summary(root: str) -> None:
    """Per market and phase: months, mean excess, 95% CI, hit rates. Read only."""
    from application.track_record_store import TrackRecordStore
    from domain.track_record import summarize

    store = TrackRecordStore(root)
    months = store.read("monthly")
    picks = store.read("pick_outcomes")

    def pct(x: object) -> str:
        return "n/a" if x is None else f"{float(str(x)) * 100:+.2f}%"

    for m in _MARKETS:
        mm = [r for r in months if r["market"] == m]
        pp = [r for r in picks if r["market"] == m]
        for phase in ("backfill", "forward"):
            s = summarize(mm, pp, phase)
            click.echo(
                f"{m} {phase}: {s['n_months']} months, mean excess {pct(s['mean_excess'])}, "
                f"95% CI [{pct(s['ci_low'])}, {pct(s['ci_high'])}], "
                f"hit21 {pct(s['hit_rate_21'])} (n={s['n_picks_21']}), "
                f"hit63 {pct(s['hit_rate_63'])} (n={s['n_picks_63']}), "
                f"maxDD {pct(s['max_dd_net'])} vs bench {pct(s['max_dd_bench'])}"
            )
