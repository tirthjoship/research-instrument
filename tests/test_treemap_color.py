from adapters.visualization.components.treemap import LENSES, lens_color


def _c(pnl: float = 0.0, verdict: str = "ok", lens: str = "pnl") -> tuple[str, str]:
    return lens_color({"pnl": pnl, "today": 0.0, "verdict": verdict}, lens)


def test_lenses_exact():
    assert LENSES == ("pnl", "today", "verdict")


def test_pnl_bins_are_quiet_for_gains_and_loud_for_losses():
    # gains are pale tints, never a saturated fill
    assert _c(75.0) == ("#CFE9DD", "#0B5A3E")
    assert _c(2.0)[0] == "#EEF1F0"
    # intensity grows toward the problem: the deepest loss is the solid red
    assert _c(-40.0) == ("#D23F45", "#FFFFFF")
    assert _c(-4.0)[0] == "#F9DADB"


def test_concentration_lens_colours_only_problems():
    assert _c(verdict="ok", lens="verdict")[0] == "#EEF0F2"
    assert _c(verdict="stop adding", lens="verdict")[0] == "#F6E3B4"
    assert _c(verdict="trim", lens="verdict") == ("#D23F45", "#FFFFFF")
    assert _c(verdict="", lens="verdict")[0] == "#F4F5F6"
