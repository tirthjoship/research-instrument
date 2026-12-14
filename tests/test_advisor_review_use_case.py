"""Advisor review use cases: tier excess series, quarterly review, decision scoring."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from application.advisor_ledger import AdvisorLedger
from application.advisor_review import (
    currency_of,
    run_quarterly_review,
    score_decisions,
    score_decisions_report,
    tier_excess_series,
)
from domain.advisor import Tier
from domain.advisor_review import SWAP_COST

D0 = datetime(2026, 1, 1)


def _series(fn, n: int = 100) -> list[tuple[datetime, float]]:  # type: ignore[no-untyped-def]
    return [(D0 + timedelta(days=i), fn(i)) for i in range(n)]


def _prices(table):  # type: ignore[no-untyped-def]
    def provider(ticker: str) -> list[tuple[datetime, float]]:
        return table.get(ticker, [])

    return provider


def _one(_t: str, _d: datetime) -> float:
    return 1.0


def test_currency_of() -> None:
    assert currency_of("AAA.TO") == "CAD"
    assert currency_of("XYZ.V") == "CAD"
    assert currency_of("AAPL") == "USD"
    assert currency_of("RELIANCE.NS") == "INR"
    assert currency_of("X.BO") == "INR"


def test_tier_excess_series_known_values() -> None:
    table = {
        "AAA": _series(lambda i: 100.0 + i),  # +10% over 10 days
        "BBB": _series(lambda i: 100.0),
        "VOO": _series(lambda i: 100.0 + 0.5 * i),
    }
    snaps = [
        {"as_of": "2026-01-01", "weights": {"AAA": 0.3, "BBB": 0.1}},
        {"as_of": "2026-01-11", "weights": {"AAA": 0.3, "BBB": 0.1}},
    ]
    membership = {"AAA": "dynamic", "BBB": "moonshot"}
    out = tier_excess_series(snaps, membership, _prices(table), _one)
    assert out[Tier.DYNAMIC] == pytest.approx([0.10 - 0.05])
    assert out[Tier.MOONSHOT] == pytest.approx([0.0 - 0.05])
    assert out[Tier.CORE] == []


def test_tier_excess_weight_normalised_and_skips_missing_prices() -> None:
    table = {
        "AAA": _series(lambda i: 100.0 + i),
        "CCC": _series(lambda i: 100.0 + 2 * i),
        "VOO": _series(lambda i: 100.0),
    }
    snaps = [
        {"as_of": "2026-01-01", "weights": {"AAA": 0.1, "CCC": 0.3, "NOPX": 0.5}},
        {"as_of": "2026-01-11", "weights": {}},
    ]
    membership = {"AAA": "dynamic", "CCC": "dynamic", "NOPX": "dynamic"}
    out = tier_excess_series(snaps, membership, _prices(table), _one)
    # (0.1*0.10 + 0.3*0.20) / 0.4 = 0.175 ; NOPX has no prices
    assert out[Tier.DYNAMIC] == pytest.approx([0.175])


def _snapshots(
    ledger: AdvisorLedger,
    dates: list[str],
    q: str = "",
    tiers: dict[str, str] | None = None,
) -> None:
    ledger.append(
        "book_snapshots",
        [
            {
                "key": d,
                "as_of": d,
                "weights": {"AAA": 0.5},
                "tiers": tiers or {"AAA": "dynamic"},
                "rules_version": "advisor-v1",
            }
            for d in dates
        ],
    )


def _review_prices() -> object:
    return _prices(
        {
            "AAA": _series(lambda i: 100.0),
            "VOO": _series(lambda i: 100.0 + i),
            "USDCAD=X": _series(lambda i: 1.35),
        }
    )


def test_quarterly_review_moves_underperformer_to_core(tmp_path: Path) -> None:
    ledger = AdvisorLedger(str(tmp_path))
    _snapshots(ledger, ["2026-01-05", "2026-02-02", "2026-03-02"], "2026Q1")
    targets = run_quarterly_review(
        ledger, _review_prices(), "2026Q1", today=date(2026, 4, 2)  # type: ignore[arg-type]
    )
    assert targets["dynamic"] == pytest.approx(0.40)
    assert targets["core"] == pytest.approx(0.40)
    assert targets["moonshot"] == pytest.approx(0.20)
    rows = ledger.read("tier_reviews")
    assert len(rows) == 1
    assert rows[0]["key"] == "2026Q1"
    assert rows[0]["rules_version"] == "advisor-v1"
    assert rows[0]["as_of"] == "2026-04-02"
    assert rows[0]["excess_means"]["dynamic"] < 0
    assert set(rows[0]["ci_lows"]) >= {"dynamic"}


def test_quarterly_review_refuses_duplicate(tmp_path: Path) -> None:
    ledger = AdvisorLedger(str(tmp_path))
    _snapshots(ledger, ["2026-01-05", "2026-02-02"], "2026Q1")
    run_quarterly_review(
        ledger, _review_prices(), "2026Q1", today=date(2026, 4, 2)  # type: ignore[arg-type]
    )
    with pytest.raises(ValueError, match="already"):
        run_quarterly_review(
            ledger, _review_prices(), "2026Q1", today=date(2026, 4, 3)  # type: ignore[arg-type]
        )
    assert len(ledger.read("tier_reviews")) == 1


def test_quarterly_review_refuses_unfinished_quarter(tmp_path: Path) -> None:
    ledger = AdvisorLedger(str(tmp_path))
    _snapshots(ledger, ["2026-01-05", "2026-02-02"], "2026Q1")
    with pytest.raises(ValueError, match="not ended"):
        run_quarterly_review(
            ledger, _review_prices(), "2026Q1", today=date(2026, 3, 31)  # type: ignore[arg-type]
        )
    assert ledger.read("tier_reviews") == []


def test_quarterly_review_starts_from_last_review_targets(tmp_path: Path) -> None:
    ledger = AdvisorLedger(str(tmp_path))
    ledger.append(
        "tier_reviews",
        [
            {
                "key": "2025Q4",
                "as_of": "2026-01-02",
                "targets": {"core": 0.40, "dynamic": 0.40, "moonshot": 0.20},
                "rules_version": "advisor-v1",
            }
        ],
    )
    _snapshots(ledger, ["2026-01-05", "2026-02-02"], "2026Q1")
    targets = run_quarterly_review(
        ledger, _review_prices(), "2026Q1", today=date(2026, 4, 2)  # type: ignore[arg-type]
    )
    assert targets["dynamic"] == pytest.approx(0.30)
    assert targets["core"] == pytest.approx(0.50)


def test_quarterly_review_rejects_bad_quarter(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="quarter"):
        run_quarterly_review(
            AdvisorLedger(str(tmp_path)), _review_prices(), "Q1-2026"  # type: ignore[arg-type]
        )


# ---- scoring -------------------------------------------------------------

ENGINE_DATE = D0 + timedelta(days=5)
OWNER_DATE = D0 + timedelta(days=10)


def _score_ledger(tmp_path: Path, action: str = "accepted") -> AdvisorLedger:
    ledger = AdvisorLedger(str(tmp_path))
    ledger.append(
        "advice",
        [
            {
                "key": "k1",
                "as_of": ENGINE_DATE.date().isoformat(),
                "kind": "trim",
                "ticker": "AAA",
                "rules_version": "advisor-v1",
            },
            {
                "key": "k2",
                "as_of": ENGINE_DATE.date().isoformat(),
                "kind": "stop_adding",
                "ticker": "AAA",
                "rules_version": "advisor-v1",
            },
        ],
    )
    ledger.record_decision("k1", action, 1.0, "", OWNER_DATE.date())
    return ledger


def _score_prices() -> object:
    return _prices(
        {
            "AAA": _series(lambda i: 100.0 * (1 + 0.01 * i)),
            "VOO": _series(lambda i: 100.0),
            "USDCAD=X": _series(lambda i: 1.35),
        }
    )


def _ret(a: int, b: int) -> float:
    return (1 + 0.01 * b) / (1 + 0.01 * a) - 1


def test_score_nothing_before_horizon(tmp_path: Path) -> None:
    ledger = _score_ledger(tmp_path)
    n = score_decisions(ledger, _score_prices(), D0.date() + timedelta(days=20))  # type: ignore[arg-type]
    assert n == 0
    assert ledger.read("decision_scores") == []


def test_score_engine_and_owner_after_21_sessions_never_twice(tmp_path: Path) -> None:
    ledger = _score_ledger(tmp_path)
    today = D0.date() + timedelta(days=35)
    assert score_decisions(ledger, _score_prices(), today) == 2  # type: ignore[arg-type]
    rows = {r["key"]: r for r in ledger.read("decision_scores")}
    eng = rows["k1|engine|21"]
    own = rows["k1|owner|21"]
    assert eng["who"] == "engine" and own["who"] == "owner"
    assert eng["date"] == ENGINE_DATE.date().isoformat()
    assert own["date"] == OWNER_DATE.date().isoformat()
    assert eng["excess"] == pytest.approx(0.0 - _ret(5, 26) - SWAP_COST)
    assert own["excess"] == pytest.approx(0.0 - _ret(10, 31) - SWAP_COST)
    assert own["horizon"] == 21
    assert score_decisions(ledger, _score_prices(), today) == 0  # type: ignore[arg-type]
    assert len(ledger.read("decision_scores")) == 2


def test_score_63_added_later(tmp_path: Path) -> None:
    ledger = _score_ledger(tmp_path)
    score_decisions(ledger, _score_prices(), D0.date() + timedelta(days=35))  # type: ignore[arg-type]
    n = score_decisions(ledger, _score_prices(), D0.date() + timedelta(days=90))  # type: ignore[arg-type]
    assert n == 2
    keys = {r["key"] for r in ledger.read("decision_scores")}
    assert keys == {f"k1|{w}|{h}" for w in ("engine", "owner") for h in (21, 63)}


def test_declined_owner_scored_as_kept(tmp_path: Path) -> None:
    ledger = _score_ledger(tmp_path, "declined")
    score_decisions(ledger, _score_prices(), D0.date() + timedelta(days=35))  # type: ignore[arg-type]
    rows = {r["key"]: r for r in ledger.read("decision_scores")}
    assert rows["k1|owner|21"]["excess"] == pytest.approx(_ret(10, 31))
    assert rows["k1|engine|21"]["excess"] < 0  # engine still scored as sold


def test_cad_ticker_uses_vfv_and_inr_skipped(tmp_path: Path) -> None:
    ledger = AdvisorLedger(str(tmp_path))
    ledger.append(
        "advice",
        [
            {"key": "c1", "as_of": "2026-01-06", "kind": "glide", "ticker": "CCC.TO"},
            {"key": "n1", "as_of": "2026-01-06", "kind": "trim", "ticker": "RIL.NS"},
        ],
    )
    prices = _prices(
        {
            "CCC.TO": _series(lambda i: 100.0),
            "VFV.TO": _series(lambda i: 100.0 + i),
            "RIL.NS": _series(lambda i: 100.0),
            "USDCAD=X": _series(lambda i: 1.35),
        }
    )
    rep = score_decisions_report(ledger, prices, D0.date() + timedelta(days=60))
    assert rep.written == 1
    assert rep.skipped == 1
    row = ledger.read("decision_scores")[0]
    assert row["key"] == "c1|engine|21"
    assert row["excess"] == pytest.approx((126 / 105 - 1) - 0.0 - SWAP_COST)


def test_fx_applied_to_usd_return(tmp_path: Path) -> None:
    ledger = AdvisorLedger(str(tmp_path))
    ledger.append(
        "advice",
        [{"key": "u1", "as_of": "2026-01-06", "kind": "trim", "ticker": "AAA"}],
    )
    prices = _prices(
        {
            "AAA": _series(lambda i: 100.0),
            "VOO": _series(lambda i: 100.0),
            "USDCAD=X": _series(lambda i: 1.0 if i <= 5 else 1.1),
        }
    )
    score_decisions(ledger, prices, D0.date() + timedelta(days=60))
    row = ledger.read("decision_scores")[0]
    # stock and VOO both up 10% in CAD from FX alone -> excess is just the cost
    assert row["excess"] == pytest.approx(-SWAP_COST)


# ---- review: cumulative intervals, per-snapshot tiers, regain ------------


def _two_quarter_prices() -> object:
    return _prices(
        {
            "AAA": _series(lambda i: 100.0 + 2 * i, 200),
            "BBB": _series(lambda i: 100.0 + 4 * i, 200),
            "VOO": _series(lambda i: 100.0 + i, 200),
            "USDCAD=X": _series(lambda i: 1.35, 200),
        }
    )


Q1 = ["2026-01-05", "2026-02-02", "2026-03-02"]
Q2 = ["2026-04-06", "2026-05-04", "2026-06-01"]


def test_cross_boundary_interval_counted_and_quarters_counted(tmp_path: Path) -> None:
    ledger = AdvisorLedger(str(tmp_path))
    _snapshots(ledger, Q1 + Q2)
    run_quarterly_review(
        ledger, _two_quarter_prices(), "2026Q2", today=date(2026, 7, 2)  # type: ignore[arg-type]
    )
    row = ledger.read("tier_reviews")[0]
    # 5 consecutive pairs, incl. 03-02 -> 04-06 across the boundary
    assert row["quarters"]["dynamic"] == 2
    prices = _two_quarter_prices()
    pts = [date.fromisoformat(d) for d in Q1 + Q2]
    idx = [(p - D0.date()).days for p in pts]
    exs = [
        ((100 + 2 * b) / (100 + 2 * a) - 1) - ((100 + b) / (100 + a) - 1)
        for a, b in zip(idx, idx[1:])
    ]
    assert row["excess_means"]["dynamic"] == pytest.approx(sum(exs) / 5)
    assert prices is not None


def test_mid_quarter_added_ticker_contributes(tmp_path: Path) -> None:
    ledger = AdvisorLedger(str(tmp_path))
    ledger.append(
        "book_snapshots",
        [
            {
                "key": "2026-01-05",
                "as_of": "2026-01-05",
                "weights": {"AAA": 0.5},
                "tiers": {"AAA": "dynamic"},
            },
            {
                "key": "2026-02-02",
                "as_of": "2026-02-02",
                "weights": {"AAA": 0.5, "BBB": 0.1},
                "tiers": {"AAA": "dynamic", "BBB": "moonshot"},
            },
            {
                "key": "2026-03-02",
                "as_of": "2026-03-02",
                "weights": {},
                "tiers": {},
            },
        ],
    )
    run_quarterly_review(
        ledger, _two_quarter_prices(), "2026Q1", today=date(2026, 4, 2)  # type: ignore[arg-type]
    )
    row = ledger.read("tier_reviews")[0]
    assert "moonshot" in row["excess_means"]
    assert row["quarters"]["moonshot"] == 1
    assert row["quarters"]["dynamic"] == 1


def test_regain_end_to_end_after_two_quarters(tmp_path: Path) -> None:
    ledger = AdvisorLedger(str(tmp_path))
    ledger.append(
        "tier_reviews",
        [
            {
                "key": "2025Q4",
                "as_of": "2026-01-02",
                "targets": {"core": 0.40, "dynamic": 0.40, "moonshot": 0.20},
                "rules_version": "advisor-v1",
            }
        ],
    )
    _snapshots(ledger, Q1 + Q2)
    targets = run_quarterly_review(
        ledger, _two_quarter_prices(), "2026Q2", today=date(2026, 7, 2)  # type: ignore[arg-type]
    )
    assert targets["dynamic"] == pytest.approx(0.50)
    assert targets["core"] == pytest.approx(0.30)
    assert ledger.read("tier_reviews")[-1]["ci_lows"]["dynamic"] > 0


def test_no_regain_with_one_quarter_of_data(tmp_path: Path) -> None:
    ledger = AdvisorLedger(str(tmp_path))
    ledger.append(
        "tier_reviews",
        [
            {
                "key": "2025Q4",
                "as_of": "2026-01-02",
                "targets": {"core": 0.40, "dynamic": 0.40, "moonshot": 0.20},
                "rules_version": "advisor-v1",
            }
        ],
    )
    _snapshots(ledger, Q1)
    targets = run_quarterly_review(
        ledger, _two_quarter_prices(), "2026Q1", today=date(2026, 4, 2)  # type: ignore[arg-type]
    )
    assert targets["dynamic"] == pytest.approx(0.40)
    assert ledger.read("tier_reviews")[-1]["quarters"]["dynamic"] == 1


# ---- scoring: route excluded, pending data -------------------------------


def test_route_decision_not_scored(tmp_path: Path) -> None:
    ledger = AdvisorLedger(str(tmp_path))
    ledger.append(
        "advice",
        [{"key": "r1", "as_of": "2026-01-06", "kind": "route", "ticker": "VOO"}],
    )
    ledger.record_decision("r1", "accepted", 1.0, "", date(2026, 1, 7))
    n = score_decisions(ledger, _score_prices(), D0.date() + timedelta(days=90))  # type: ignore[arg-type]
    assert n == 0
    assert ledger.read("decision_scores") == []


def test_pending_missing_data_counted_and_retried(tmp_path: Path) -> None:
    ledger = AdvisorLedger(str(tmp_path))
    ledger.append(
        "advice",
        [{"key": "u1", "as_of": "2026-01-06", "kind": "trim", "ticker": "AAA"}],
    )
    table = {
        "AAA": _series(lambda i: 100.0),
        "USDCAD=X": _series(lambda i: 1.35),
    }
    today = D0.date() + timedelta(days=60)
    rep = score_decisions_report(ledger, _prices(table), today)  # no VOO series
    assert rep.written == 0
    assert rep.pending_missing_data == 1  # only the 21-session horizon has elapsed
    table["VOO"] = _series(lambda i: 100.0)
    rep = score_decisions_report(ledger, _prices(table), today)
    assert rep.written == 1
    assert rep.pending_missing_data == 0


def test_voided_advice_is_never_scored(tmp_path: Path) -> None:
    ledger = AdvisorLedger(str(tmp_path))
    ledger.append(
        "advice",
        [
            {
                "key": "kv",
                "as_of": ENGINE_DATE.date().isoformat(),
                "kind": "trim",
                "ticker": "AAA",
                "rules_version": "advisor-v1",
            }
        ],
    )
    ledger.void("kv", "issued by a bug", ENGINE_DATE.date())
    today = D0.date() + timedelta(days=100)
    assert score_decisions(ledger, _score_prices(), today) == 0  # type: ignore[arg-type]
