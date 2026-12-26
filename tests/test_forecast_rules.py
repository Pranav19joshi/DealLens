"""Rules added after checking our values against the market: better inputs and a longer forecast."""

from datetime import date

import pandas as pd
import pytest
from test_market import EMPTY, annual_cash, annual_income, quarterly_cash, quarterly_income, table  # noqa: F401

from deallens.data.market import build_figures, expected_growth
from deallens.engine.peer_filter import filter_peers
from deallens.engine.valuation import value_company
from deallens.engine.wacc import compute_wacc


def forecasts(this=(110, 100, 5), following=(132, 110, 5)):
    rows = [dict(zip(("avg", "yearAgoRevenue", "numberOfAnalysts"), r)) for r in (this, following)]
    return pd.DataFrame(rows, index=["0y", "+1y"])


# --- reading Yahoo ---


def test_half_filled_newest_quarter_uses_the_four_before(annual_income, annual_cash, quarterly_cash):  # noqa: F811
    # Like Nvidia: sales are out for the newest quarter, profit isn't yet.
    ends = ["2026-12-31", "2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31"]
    quarters = table(
        ends, Total_Revenue=[400, 300, 280, 270, 250], Operating_Income=[None, 45, 42, 40, 38],
        Reconciled_Depreciation=[None, 14, 13, 13, 12],
    )
    f = build_figures(annual_income, quarters, annual_cash, quarterly_cash)
    assert (f.period_type, f.period_end, f.revenue) == ("TTM", date(2026, 9, 30), 1100)


@pytest.mark.parametrize(
    "normalized, margin, used",
    [
        (130, 0.08, 80),  # both other figures are far lower: 130 - 50 of D&A
        (130, 0.15, 150),  # Yahoo's own margin agrees with the statements
        (190, 0.08, 150),  # the normalized figure agrees with the statements
        (130, None, 150),
        (40, 0.02, 150),  # never replaced by a loss
    ],
)
def test_overstated_profit_needs_two_witnesses(annual_income, annual_cash, normalized, margin, used):  # noqa: F811
    annual_income.loc["Normalized EBITDA"] = [normalized, 100]
    f = build_figures(annual_income, EMPTY, annual_cash, EMPTY, margin)
    assert f.operating_income == used
    assert f.ebitda_prior == (100 if used == 80 else 140)
    assert any("leaves out costs" in x for x in f.flags) == (used == 80)


def test_expected_growth_covers_the_next_twelve_months():
    year_end = date(2026, 3, 31)
    assert expected_growth(forecasts(), year_end, year_end, 100) == pytest.approx(0.10)
    # Half way through the year: half of each year's sales.
    half = expected_growth(forecasts(), date(2026, 9, 30), year_end, 100)
    assert half == pytest.approx((110 + 132) / (100 + 110) - 1, abs=0.001)


def test_expected_growth_needs_enough_analysts():
    day = date(2026, 3, 31)
    assert expected_growth(forecasts(this=(110, 100, 2)), day, day, 100) is None
    assert expected_growth(forecasts(following=(0, 0, 9)), day, day, 100) is None
    assert expected_growth(pd.DataFrame(), day, day, 100) is None
    assert expected_growth(None, day, day, 100) is None


def test_forecast_is_ignored_when_it_starts_from_the_wrong_sales():
    day = date(2026, 3, 31)
    # Like Sony: the "year ago" figure is a small part of the reported year.
    sony = forecasts(this=(13.3, 0.8, 22), following=(13.0, 13.3, 22))
    assert expected_growth(sony, day, day, 12.5) is None
    assert expected_growth(forecasts(), day, day, 108) is not None
    assert expected_growth(forecasts(), day, day, 115) is None


def test_forecast_starts_from_the_newest_sales(annual_income, annual_cash):  # noqa: F811
    # Like Broadcom: the new year's sales are out, its profit isn't.
    annual_income.loc["Operating Income", pd.Timestamp("2026-03-31")] = None
    f = build_figures(annual_income, EMPTY, annual_cash, EMPTY)
    assert (f.revenue, f.period_end) == (800, date(2025, 3, 31))
    assert (f.year_revenue, f.year_end) == (1000, date(2026, 3, 31))


# --- engine ---


@pytest.fixture
def value(make_fin, make_candidate, assumptions, inr):
    def _value(**changes):
        fin = make_fin(**changes)
        return value_company(fin, filter_peers(fin, [make_candidate(f"P{i}") for i in range(6)], assumptions), assumptions, inr)

    return _value


def test_forecast_replaces_last_years_growth(value):
    past, expected = value().dcf, value(expected_growth=0.05).dcf
    assert (past.growth_basis, expected.growth_basis) == ("past", "expected")
    assert past.years[0].growth == pytest.approx(500 / 425 - 1)
    assert expected.years[0].growth == pytest.approx(0.05)
    assert value(expected_growth=0.90).dcf.years[0].growth == 0.25


def test_longer_forecast_fades_growth_over_all_years(value, assumptions):
    short = value().dcf
    assumptions.dcf.years = 10
    long = value().dcf
    assert len(long.years) == 10
    assert long.years[-1].growth == pytest.approx(long.terminal_growth)
    assert long.years[4].growth > short.years[4].growth
    assert long.equity.mid > short.equity.mid and long.terminal_value_share < short.terminal_value_share


def test_beta_is_pulled_towards_the_market(make_fin, make_candidate, assumptions, inr):
    peers = [make_candidate(f"P{i}", beta=0.1, debt_to_equity=0).peer for i in range(6)]
    assert compute_wacc(make_fin(), peers, inr, assumptions.wacc)[0].unlevered_beta == pytest.approx(0.1)
    assumptions.wacc.beta_pull = 1 / 3
    assert compute_wacc(make_fin(), peers, inr, assumptions.wacc)[0].unlevered_beta == pytest.approx(0.4)


def test_peers_are_matched_on_expected_growth_when_both_have_it(make_fin, make_candidate, assumptions):
    assumptions.peers.max_growth_gap = 0.10
    fin = make_fin(expected_growth=0.50)
    fast = [make_candidate(f"FAST{i}", growth=-0.2, expected_growth=0.50) for i in range(6)]
    slow = make_candidate("SLOW", growth=0.18, expected_growth=0.02)
    unknown = make_candidate("UNKNOWN", growth=0.18)
    result = filter_peers(fin, [slow, unknown, *fast], assumptions)
    # Without a forecast, last year's growth is compared instead: 18% against 17.6%.
    assert {p.ticker for p in result.selected} == {c.peer.ticker for c in fast} | {"UNKNOWN"}
    assert "growth of 2% is far from the target's 50%" in result.excluded[0].reason
