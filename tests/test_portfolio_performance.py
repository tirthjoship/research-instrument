from adapters.visualization.components.portfolio_performance import build_perf_figure


def test_build_perf_figure_two_traces():
    fig = build_perf_figure(
        port_pct=[0.0, 4.0, 11.1],
        spy_pct=[0.0, 3.0, 7.1],
        labels=["Mar", "Apr", "Jun"],
    )
    # two line traces (portfolio + spy)
    names = [t.name for t in fig.data]
    assert "Portfolio" in names and "SPY" in names


def test_window_alpha_reads_both_line_ends():
    from adapters.visualization.components.portfolio_performance import window_alpha

    assert window_alpha([0.0, 12.0], [0.0, 20.0]) == -8.0
    assert window_alpha([], [1.0]) is None
    # equals the difference of the rounded end labels (17.5 - 14.8)
    assert window_alpha([17.46], [14.84]) == 2.7


def test_perf_lines_are_named_at_their_ends_with_units():
    fig = build_perf_figure(
        port_pct=[0.0, 11.1], spy_pct=[0.0, 7.1], labels=["Mar", "Jun"]
    )
    texts = [a.text for a in fig.layout.annotations]
    assert "Book +11.1%" in texts and "SPY +7.1%" in texts
    assert fig.layout.yaxis.ticksuffix == "%"
