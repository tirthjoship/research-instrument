def test_read_holdings_maps_tsx_suffix_and_parses(tmp_path):
    from application.holdings_reader import read_holdings

    p = tmp_path / "h.csv"
    p.write_text(
        "Symbol,Quantity,Book Value (CAD),Market Value,Account Type,Exchange\n"
        "RY,10,1000,1200,TFSA,TSX\n"
        "AAPL,5,500,800,RRSP,NASDAQ\n"
        "BRK.B,2,600,700,Non-registered,NYSE\n"
        ",0,0,0,TFSA,?\n"
    )
    hs = read_holdings(str(p))
    by = {h.ticker: h for h in hs}
    assert "RY.TO" in by
    assert "AAPL" in by
    assert "BRK-B" in by
    assert len(hs) == 3
    assert by["RY.TO"].account_type == "TFSA"
    assert by["RY.TO"].cost_basis == 1000.0


def test_read_holdings_missing_file_returns_empty(tmp_path):
    from application.holdings_reader import read_holdings

    assert read_holdings(str(tmp_path / "nope.csv")) == []


def test_aggregate_to_book_sums_duplicate_tickers_across_accounts():
    """Same ticker in two accounts → one domain Holding, shares + cost summed,
    purchase_price = total_cost / total_shares (book-value weighted)."""
    from application.holdings_reader import Holding, aggregate_to_book

    csv_holdings = [
        Holding(ticker="AC.TO", shares=30.0, cost_basis=600.0, account_type="FHSA"),
        Holding(ticker="AC.TO", shares=70.0, cost_basis=1400.0, account_type="TFSA"),
        Holding(ticker="WMT", shares=10.0, cost_basis=1000.0, account_type="RRSP"),
    ]
    book = aggregate_to_book(csv_holdings)
    by = {h.symbol: h for h in book}
    assert set(by) == {"AC.TO", "WMT"}
    # 100 shares total, $2000 total cost → $20.00/share weighted
    assert by["AC.TO"].quantity == 100.0
    assert by["AC.TO"].purchase_price == 20.0
    assert by["WMT"].quantity == 10.0
    assert by["WMT"].purchase_price == 100.0


def test_aggregate_to_book_skips_non_positive_cost():
    """Rows that can't yield a positive purchase_price are dropped (domain Holding
    forbids purchase_price <= 0), not fabricated."""
    from application.holdings_reader import Holding, aggregate_to_book

    csv_holdings = [
        Holding(ticker="CASH.TO", shares=5.0, cost_basis=0.0, account_type="TFSA"),
        Holding(ticker="RY.TO", shares=10.0, cost_basis=500.0, account_type="TFSA"),
    ]
    book = aggregate_to_book(csv_holdings)
    symbols = {h.symbol for h in book}
    assert symbols == {"RY.TO"}


def test_aggregate_to_book_empty_returns_empty():
    from application.holdings_reader import aggregate_to_book

    assert aggregate_to_book([]) == []


def test_to_yf_maps_nse_exchange():
    from application.holdings_reader import _to_yf

    assert _to_yf("RELIANCE", "NSE") == "RELIANCE.NS"


def test_to_yf_maps_bse_exchange():
    from application.holdings_reader import _to_yf

    assert _to_yf("RELIANCE", "BSE") == "RELIANCE.BO"


def test_to_yf_unmapped_exchange_falls_through_unchanged():
    """An exchange string not in any known set (typo, or a market this repo
    doesn't support yet) should return the bare symbol, not silently guess
    a suffix — matches the existing US fallback behavior."""
    from application.holdings_reader import _to_yf

    assert _to_yf("FOO", "NYSE") == "FOO"


def test_aggregate_holdings_by_ticker_sums_across_accounts():
    """Same ticker in two accounts -> one Holding, shares + cost summed."""
    from application.holdings_reader import Holding, aggregate_holdings_by_ticker

    raw = [
        Holding(ticker="SOUN", shares=12.0, cost_basis=300.0, account_type="FHSA"),
        Holding(ticker="SOUN", shares=8.0, cost_basis=250.0, account_type="TFSA"),
        Holding(ticker="WMT", shares=10.0, cost_basis=1000.0, account_type="RRSP"),
    ]
    out = aggregate_holdings_by_ticker(raw)
    by = {h.ticker: h for h in out}

    assert set(by) == {"SOUN", "WMT"}
    assert by["SOUN"].shares == 20.0
    assert by["SOUN"].cost_basis == 550.0
    assert by["WMT"].shares == 10.0


def test_aggregate_holdings_by_ticker_same_account_keeps_account_type():
    from application.holdings_reader import Holding, aggregate_holdings_by_ticker

    raw = [
        Holding(ticker="AAPL", shares=5.0, cost_basis=900.0, account_type="TFSA"),
        Holding(ticker="AAPL", shares=3.0, cost_basis=540.0, account_type="TFSA"),
    ]
    out = aggregate_holdings_by_ticker(raw)
    assert out[0].account_type == "TFSA"


def test_aggregate_holdings_by_ticker_mixed_accounts_clears_account_type():
    """A ticker split across a registered (TFSA) and a non-registered account must
    NOT keep either label — the aggregated row's account_type becomes empty so
    application/narrator.py's capital-gains-tax-friction claim is correctly
    suppressed for the whole position, never falsely claimed for the
    non-registered portion."""
    from application.holdings_reader import Holding, aggregate_holdings_by_ticker

    raw = [
        Holding(ticker="MSFT", shares=4.0, cost_basis=800.0, account_type="TFSA"),
        Holding(
            ticker="MSFT", shares=6.0, cost_basis=1200.0, account_type="Non-registered"
        ),
    ]
    out = aggregate_holdings_by_ticker(raw)
    assert out[0].account_type == ""


def test_aggregate_holdings_by_ticker_single_lot_passthrough():
    from application.holdings_reader import Holding, aggregate_holdings_by_ticker

    raw = [Holding(ticker="NVDA", shares=2.0, cost_basis=400.0, account_type="RRSP")]
    out = aggregate_holdings_by_ticker(raw)
    assert out == raw


def test_read_holdings_currency_from_ticker_when_column_missing(tmp_path):
    from application.holdings_reader import read_holdings

    p = tmp_path / "h.csv"
    p.write_text(
        "Symbol,Quantity,Account Type,Exchange\n"
        "RY,10,TFSA,TSX\n"
        "AAPL,5,RRSP,NASDAQ\n"
        "RELIANCE,3,RRSP,NSE\n"
        "XYZ,4,RRSP,TSXV\n"
    )
    by = {h.ticker: h.currency for h in read_holdings(str(p))}
    assert by == {"RY.TO": "CAD", "AAPL": "USD", "RELIANCE.NS": "INR", "XYZ.V": "CAD"}


def test_read_holdings_currency_column_wins(tmp_path):
    from application.holdings_reader import read_holdings

    p = tmp_path / "h.csv"
    p.write_text(
        "Symbol,Quantity,Account Type,Exchange,Market Price Currency\n"
        "SHOP,1,TFSA,NYSE,cad\n"
        "MSFT,1,TFSA,NASDAQ,\n"
    )
    by = {h.ticker: h.currency for h in read_holdings(str(p))}
    assert by == {"SHOP": "CAD", "MSFT": "USD"}


def test_currency_of_single_source():
    from application import advisor_review, holdings_reader
    from domain.ticker_currency import currency_of

    assert advisor_review.currency_of is currency_of
    assert holdings_reader.currency_of is currency_of


_WS_HEADER = (
    "Account Type,Symbol,Exchange,Security Type,Quantity,Market Price,"
    "Market Price Currency,Book Value (CAD),Market Value,Market Value Currency\n"
)


def test_read_holdings_skips_currency_rows(tmp_path):
    """Cash lines in a Wealthsimple export (Security Type CURRENCY) are cash,
    not positions: a 'USD' row must never become the ticker USD."""
    from application.holdings_reader import read_holdings

    p = tmp_path / "h.csv"
    p.write_text(
        _WS_HEADER
        + "TFSA,USD,,CURRENCY,919.3,1,USD,919.3,919.3,USD\n"
        + "RRSP,CAD,,CURRENCY,50,1,CAD,50,50,CAD\n"
        + "TFSA,AAPL,NASDAQ,EQUITY,2,200,USD,400,400,USD\n"
    )
    assert [h.ticker for h in read_holdings(str(p))] == ["AAPL"]


def test_to_yf_does_not_double_an_existing_exchange_suffix():
    """Some TSX rows already carry '.TO' (BCE.TO); others don't (AC)."""
    from application.holdings_reader import _to_yf

    assert _to_yf("BCE.TO", "TSX") == "BCE.TO"
    assert _to_yf("bce.to", "XTSE") == "bce.TO"
    assert _to_yf("AC", "TSX") == "AC.TO"
    assert _to_yf("CTC.A", "TSX") == "CTC-A.TO"
    assert _to_yf("ABC.V", "TSXV") == "ABC.V"
    assert _to_yf("BRK.B", "NYSE") == "BRK-B"
