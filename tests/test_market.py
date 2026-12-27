"""Yahoo statement handling, with made-up tables."""

from datetime import date

import pandas as pd
import pytest

from deallens.data.errors import MarketDataError
from deallens.data.market import (
    UnsupportedCompany,
    YahooSource,
    build_figures,
    compute_beta,
    equity_stakes,
    is_bank_or_insurer,
    latest_balance,
    profit_growth,
    statement_currency,
)

EMPTY = pd.DataFrame()
YEARS = ["2026-03-31", "2025-03-31"]
QUARTERS = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31"]


def table(columns, **rows):
    return pd.DataFrame(
        {pd.Timestamp(c): [v[i] for v in rows.values()] for i, c in enumerate(columns)},
        index=[k.replace("_", " ") for k in rows],
    )


@pytest.fixture
def annual_income():
    return table(
        YEARS, Total_Revenue=[1000, 800], Operating_Income=[150, 100], Reconciled_Depreciation=[50, 40],
        EBIT=[190, 130], Interest_Expense=[10, 9], Tax_Provision=[45, 30], Pretax_Income=[180, 120],
    )


@pytest.fixture
def annual_cash():
    return table(YEARS, Capital_Expenditure=[-70, -60], Change_In_Working_Capital=[-12, 5])


@pytest.fixture
def quarterly_income():
    return table(
        QUARTERS, Total_Revenue=[300, 280, 270, 250], Operating_Income=[45, 42, 40, 38],
        Reconciled_Depreciation=[14, 13, 13, 12],
    )


@pytest.fixture
def quarterly_cash():
    return table(QUARTERS, Capital_Expenditure=[-20, -18, -18, -17])


def test_full_year(annual_income, annual_cash):
    f = build_figures(annual_income, EMPTY, annual_cash, EMPTY)
    assert f.flags == []
    assert (f.period_type, f.period_end) == ("FY", date(2026, 3, 31))
    assert f.ebitda == 200  # operating income + D&A, not Yahoo's EBIT of 190 + D&A
    assert (f.revenue_prior, f.ebitda_prior) == (800, 140)
    assert f.tax_rate == 0.25
    assert (f.capex, f.working_capital_change) == (70, 12)  # cash out becomes positive


def test_trailing_year_keeps_last_years_growth(annual_income, quarterly_income, annual_cash, quarterly_cash):
    f = build_figures(annual_income, quarterly_income, annual_cash, quarterly_cash)
    assert (f.period_type, f.period_end) == ("TTM", date(2026, 9, 30))
    assert (f.revenue, f.ebitda, f.capex) == (1100, 217, 73)
    assert f.revenue / f.revenue_prior == pytest.approx(1000 / 800)
    assert f.ebitda_prior / f.revenue_prior == pytest.approx(140 / 800)
    assert f.interest_expense is None and "scaled" in f.flags[0]


@pytest.mark.parametrize("problem", ["missing value", "gap", "not newer"])
def test_incomplete_quarters_fall_back_to_full_year(
    annual_income, quarterly_income, annual_cash, quarterly_cash, problem
):
    if problem == "missing value":
        quarterly_income.loc["Operating Income", pd.Timestamp("2025-12-31")] = None
    elif problem == "gap":
        quarterly_income = quarterly_income.rename(
            columns={pd.Timestamp("2025-12-31"): pd.Timestamp("2025-09-30")}
        )
    else:
        # Four good quarters that end with the full year add nothing new.
        ends = ["2026-03-31", "2025-12-31", "2025-09-30", "2025-06-30"]
        quarterly_income.columns = [pd.Timestamp(e) for e in ends]
    f = build_figures(annual_income, quarterly_income, annual_cash, quarterly_cash)
    assert (f.period_type, f.revenue) == ("FY", 1000)


def test_missing_quarterly_cash_flow_is_scaled(annual_income, quarterly_income, annual_cash):
    f = build_figures(annual_income, quarterly_income, annual_cash, EMPTY)
    assert f.period_type == "TTM"
    assert f.capex == pytest.approx(70 * 1.1)
    assert f.working_capital_change == pytest.approx(12 * 1.1)
    assert any("Cash flow figures are scaled" in x for x in f.flags)


def test_half_filled_newest_year_uses_the_one_before(annual_income, annual_cash):
    annual_income.loc["Operating Income", pd.Timestamp("2026-03-31")] = None
    f = build_figures(annual_income, EMPTY, annual_cash, EMPTY)
    assert (f.revenue, f.period_end) == (800, date(2025, 3, 31))
    assert f.revenue_prior is None and "incomplete" in f.flags[0]


def test_operating_income_far_from_ebit_is_flagged(annual_income, annual_cash):
    annual_income.loc["EBIT", pd.Timestamp("2026-03-31")] = 60
    f = build_figures(annual_income, EMPTY, annual_cash, EMPTY)
    assert "far apart" in f.flags[0]


def test_wrong_currency_label_is_corrected():
    def rate(source, target):
        return {("USD", "INR"): 90}[source, target]

    # Like HCL Technologies: labelled USD, but the statements are in rupees.
    assert statement_currency("USD", "INR", 1300, 14.8, rate) == "INR"
    assert statement_currency("USD", "INR", 14, 14.8, rate) == "USD"
    assert statement_currency("INR", "INR", 1300, None, rate) == "INR"
    with pytest.raises(MarketDataError, match="unclear"):
        statement_currency("USD", "USD", 1300, 14.8, rate)


def test_statement_problems(annual_income, annual_cash):
    with pytest.raises(MarketDataError, match="no revenue"):
        build_figures(EMPTY, EMPTY, EMPTY, EMPTY)
    with pytest.raises(MarketDataError, match="no operating income"):
        build_figures(annual_income.drop("Operating Income"), EMPTY, annual_cash, EMPTY)


def test_stakes_come_from_the_newest_sheet_that_has_them():
    quarterly = table(["2026-09-30"], Long_Term_Equity_Investment=[None])
    annual = table(["2026-03-31"], Long_Term_Equity_Investment=[40])
    assert equity_stakes(quarterly, annual) == 40 and equity_stakes(EMPTY, EMPTY) is None


def test_profit_forecast_mixes_two_years():
    rows = {"0y": dict(numberOfAnalysts=5, yearAgoEps=2.0, avg=2.2), "+1y": dict(numberOfAnalysts=5, yearAgoEps=2.2, avg=2.42)}
    table = pd.DataFrame(rows).T
    assert profit_growth(table, date(2026, 9, 30), date(2026, 3, 31)) == pytest.approx(0.10)
    table.loc["0y", "yearAgoEps"] = -1
    assert profit_growth(table, date(2026, 9, 30), date(2026, 3, 31)) is None


def test_newest_balance_sheet_with_cash_wins():
    quarterly = table(["2026-09-30", "2026-06-30"], Total_Debt=[None, 90], Cash_And_Cash_Equivalents=[None, 30])
    annual = table(["2026-03-31"], Total_Debt=[80], Cash_And_Cash_Equivalents=[20])
    assert latest_balance(quarterly, annual) == {"total_debt": 90, "lease_debt": None, "cash": 30, "minority_interest": None}
    assert latest_balance(EMPTY, annual)["total_debt"] == 80
    assert latest_balance(EMPTY, EMPTY)["cash"] is None


def test_beta():
    months = pd.date_range("2022-01-01", periods=40, freq="MS", tz="Asia/Kolkata")
    moves = [0.03 if i % 3 else -0.04 for i in range(40)]
    index = pd.Series([1 + m for m in moves], months).cumprod()
    stock = pd.Series([1 + 1.5 * m for m in moves], months).cumprod()
    assert compute_beta(stock, index) == pytest.approx(1.5)
    assert compute_beta(stock[:20], index) is None


class FakeTicker:
    def __init__(self, info):
        self.info = info


@pytest.mark.parametrize(
    "info, error",
    [
        ({}, "not found"),
        ({"quoteType": "ETF", "longName": "Fund"}, "not found"),
        ({"quoteType": "EQUITY", "longName": "X", "exchange": "ZZZ"}, "unknown exchange"),
        ({"quoteType": "EQUITY", "longName": "X", "exchange": "NSI"}, "market cap"),
    ],
)
def test_unusable_tickers(monkeypatch, info, error):
    monkeypatch.setattr("deallens.data.market.yf.Ticker", lambda t: FakeTicker(info))
    with pytest.raises(MarketDataError, match=error):
        YahooSource().fetch("X")


def test_banks_are_refused(monkeypatch):
    info = {"quoteType": "EQUITY", "longName": "A Bank", "industry": "Banks - Regional"}
    monkeypatch.setattr("deallens.data.market.yf.Ticker", lambda t: FakeTicker(info))
    with pytest.raises(UnsupportedCompany):
        YahooSource().fetch("BANK")
    assert is_bank_or_insurer({"industry": "Insurance - Life"})
    assert not is_bank_or_insurer({"industry": None})
