"""The rules added after testing against market prices. The frozen test config has them switched off."""

from datetime import date
from math import exp

import pytest

from deallens.config import load_assumptions
from deallens.data.market import CompanyData, PeriodFigures
from deallens.engine.dcf import discount
from deallens.engine.learned import industry_level, main_industry, value_learned
from deallens.engine.peer_filter import filter_peers
from deallens.engine.valuation import value_company
from deallens.engine.verdict import decide
from deallens.schemas import LEASES_OUT, ODD_PROFIT, SALES_DROP, LearnedModel, PdfDraft, PdfFigures
from deallens.stages.extract import financials_from_market
from deallens.stages.read_pdf import draft_financials


@pytest.fixture
def run(make_fin, make_candidate, inr):
    def _run(growth_effect=1.0, peer=None, **changes):
        a = load_assumptions()
        a.comps.growth_effect, a.learned = growth_effect, None
        fin = make_fin(is_private=False, **changes)
        return value_company(fin, filter_peers(fin, [make_candidate(f"P{i}", **(peer or {})) for i in range(6)], a), a, inr)

    return _run


@pytest.mark.parametrize("own, change", [(0.20, 0.05), (0.10, -0.05), (0.90, 0.20)])
def test_a_faster_grower_gets_a_higher_multiple(run, own, change):
    result = run(peer={"expected_growth": 0.15}, expected_growth=own)
    assert result.comps.multiple.mid == pytest.approx(12 * exp(change))


def test_growth_effect_can_be_switched_off(run):
    assert run(growth_effect=0, peer={"expected_growth": 0.15}, expected_growth=0.3).comps.multiple.mid == 12


def test_mid_year_cash_is_worth_half_a_year_more():
    assert discount([10, 20], 0.21, 0.05, True)[0] == pytest.approx(1.1 * discount([10, 20], 0.21, 0.05)[0])


@pytest.mark.parametrize(
    "changes, confidence",
    [
        ({}, "High"),
        ({"total_debt": 600}, "Medium"),
        ({"flags": [ODD_PROFIT]}, "Medium"),
        ({"expected_growth": -0.05}, "Medium"),
        ({"total_debt": 600, "flags": [ODD_PROFIT]}, "Low"),
    ],
)
def test_doubts_lower_confidence(run, changes, confidence):
    result = run(**changes)
    assert result.confidence == confidence
    assert result.typical_error == load_assumptions().doubts.typical_error[confidence]


def test_a_sales_multiple_is_cut_for_a_thin_margin(run):
    # EBITDA of 5 on sales of 500 is under 2%, and the peers earn 18%.
    result = run(growth_effect=0, ebitda=5, ebit=1, da=4)
    assert result.comps.multiple_used == "ev_revenue"
    assert result.comps.multiple.mid == pytest.approx(2 * (0.02 / 0.18) ** 0.5)


def test_too_much_debt_means_no_fair_value(run):
    result = run(total_debt=900)
    assert result.blended is None and result.confidence == "Low" and result.typical_error is None
    assert decide(500, result, "Low", load_assumptions().verdict, 4).verdict == "Manual Review"


@pytest.mark.parametrize("home, debt, flagged", [("US", 400, True), ("IN", 1000, False)])
def test_leases_are_left_out_of_debt_only_for_us_companies(home, debt, flagged):
    figures = PeriodFigures("FY", date(2026, 3, 31), revenue=5000, operating_income=700, da=100)
    company = CompanyData("X", "X Inc", "", "", home, home, "USD", "USD", 9e9, 1, 1000, 50, None, figures, lease_debt=600)
    assert company.total_debt == debt
    assert (LEASES_OUT in financials_from_market(company).flags) is flagged


@pytest.mark.parametrize("country, debt", [("US", 32.5), ("IN", 35)])
def test_pdf_leases_follow_the_same_rule(country, debt):
    figures = PdfFigures(revenue=50000, revenue_prior=44000, ebit=6000, da=1500, total_debt=3250 + 250, lease_debt=250, cash=900)
    draft = PdfDraft(company_name="X", business_summary="Pumps", country=country, is_private=True, currency="INR", unit="lakh", period_end=date(2026, 3, 31), figures=figures)
    assert draft_financials(draft, [], load_assumptions().validation)[0].total_debt == pytest.approx(debt)


def pick(make_fin, make_candidate, *kinds):
    """kinds: (ticker, business, sales compared with the target's, growth)."""
    candidates = [make_candidate(t, business=b, revenue_vs_target=size, growth=g) for t, b, size, g in kinds]
    return [p.ticker for p in filter_peers(make_fin(), candidates, load_assumptions()).selected]


def test_peers_are_a_mix_of_business_and_size(make_fin, make_candidate):
    # The target grows 17.6%, so a lower number is the more similar one.
    big = [(f"BIG{i}", "same", 50, 0.18 + i / 1000) for i in range(6)]
    small = [(f"SIZE{i}", "same", 2, 0.20 + i / 1000) for i in range(4)]
    close = [(f"CLOSE{i}", "close", 50, 0.18 + i / 1000) for i in range(5)]
    chosen = pick(make_fin, make_candidate, *close, *small, *big)
    assert chosen == ["BIG0", "BIG1", "BIG2", "BIG3", "BIG4", "SIZE0", "SIZE1", "SIZE2", "CLOSE0", "CLOSE1"]


def test_close_businesses_only_fill_up_to_the_minimum(make_fin, make_candidate):
    same = [(f"S{i}", "same", 50, 0.18) for i in range(2)]
    chosen = pick(make_fin, make_candidate, *same, *[(f"C{i}", "close", 50, 0.18) for i in range(9)])
    assert chosen == ["S0", "S1", "C0", "C1", "C2", "C3"]


def test_a_neighbouring_business_is_dropped_for_growth_first(make_fin, make_candidate):
    same = [(f"S{i}", "same", 1, 0.40) for i in range(10)]
    assert "C" not in pick(make_fin, make_candidate, *same, ("C", "close", 1, 0.30))


# --- learned pricing ---


def model(**changes):
    base = dict(
        fitted=date(2026, 12, 27), companies=100, average=2.0, countries={"IN": 2.2}, industries={"Pumps": (9.0, 3), "IN|Pumps": (3.2, 1)},
        shrink=3, weights=[0.1] + [0.0] * 8 + [0.5], means=[0.1] + [0.0] * 8 + [2.0], spreads=[0.1] + [1.0] * 9, half_range=0.3,
    )  # fmt: skip
    return LearnedModel(**{**base, **changes})


def test_small_industries_stay_near_the_country_average():
    level = industry_level(model(), "Pumps", "IN")
    assert level == pytest.approx((3.2 + 3 * (9 + 3 * 2.2) / 6) / 4)
    assert industry_level(model(), "Unknown", "XX") == 2.0


def test_learned_value_uses_growth_and_industry(make_fin):
    fin = make_fin(is_private=False, industry="Pumps", expected_growth=0.2)
    value = value_learned(fin, [], 50, model(), load_assumptions().comps)
    log_multiple = 2.0 + 0.1 + 0.5 * (industry_level(model(), "Pumps", "IN") - 2)
    assert value.mid == pytest.approx(exp(log_multiple) * 90 - 50)
    assert value.low < value.mid < value.high


def test_private_company_takes_its_industry_from_the_same_business(make_fin, make_candidate):
    peers = [make_candidate(t, industry=i, business=b).peer for t, i, b in [("A", "Pumps", "same"), ("B", "Steel", "close"), ("C", "Steel", "close")]]
    assert main_industry(make_fin(), peers) == "Pumps"


def test_learned_value_is_mixed_in(make_fin, make_candidate, inr):
    a = load_assumptions()
    a.learned, a.blend.learned_weight = model(), 0.5
    fin = make_fin(is_private=False, industry="Pumps")
    peers = filter_peers(fin, [make_candidate(f"P{i}") for i in range(6)], a)
    mixed = value_company(fin, peers, a, inr)
    a.blend.learned_weight = 0
    plain = value_company(fin, peers, a, inr)
    assert mixed.blended.mid == pytest.approx((mixed.ml_model.mid * plain.blended.mid) ** 0.5)


def test_learned_answers_from_ebitda_and_profit_are_averaged(make_fin):
    flat = dict(weights=[0.0] * 10, half_range=0)
    three = model(**flat, shares=model(average=1.5, **flat), profit=model(average=3.0, **flat))
    fin = make_fin(is_private=False, industry="Pumps")
    value = value_learned(fin, [], 50, three, load_assumptions().comps)
    parts = [exp(2) * fin.ebitda - 50, exp(1.5) * fin.ebitda, exp(3) * fin.net_income]
    assert value.mid == pytest.approx((parts[0] * parts[1] * parts[2]) ** (1 / 3))


def test_very_heavy_debt_is_valued_from_profit(make_fin, make_candidate, inr):
    a = load_assumptions()
    a.learned = model(profit=model(average=2.5))
    fin = make_fin(is_private=False, industry="Pumps", total_debt=1000, cash=0)
    peers = filter_peers(fin, [make_candidate(f"P{i}") for i in range(6)], a)
    result = value_company(fin, peers, a, inr)
    assert result.blended.mid == result.ml_model.mid and result.confidence == "Low"
    assert value_company(fin.model_copy(update={"net_income": -5}), peers, a, inr).blended is None


def test_sales_alone_give_a_low_confidence_value(run):
    result = run(growth_effect=0, ebitda=None, ebit=None, da=None)
    assert result.comps.multiple.mid == 2 and result.confidence == "Low" and result.ml_model is None
    assert any("sales alone" in w for w in result.warnings)


def test_range_is_at_least_as_wide_as_the_typical_miss(run):
    result = run()
    assert result.blended.high >= result.blended.mid * (1 + result.typical_error)
    assert result.blended.low <= result.blended.mid / (1 + result.typical_error)


def test_a_very_different_second_opinion_lowers_confidence(make_fin, make_candidate, inr):
    a, fin = load_assumptions(), make_fin(is_private=False, industry="Pumps")
    peers = filter_peers(fin, [make_candidate(f"P{i}") for i in range(6)], a)
    a.learned = None
    before = value_company(fin, peers, a, inr)
    a.blend.learned_weight = 0
    a.learned = model(average=4.0)
    after = value_company(fin, peers, a, inr)
    assert (before.confidence, after.confidence) == ("High", "Medium") and before.blended.mid == after.blended.mid


def test_private_companies_never_get_high_confidence(make_fin, make_candidate, inr):
    a, fin = load_assumptions(), make_fin(is_private=True)
    a.learned = None
    result = value_company(fin, filter_peers(fin, [make_candidate(f"P{i}") for i in range(6)], a), a, inr)
    assert result.confidence == "Medium"


def test_half_of_the_value_after_the_last_year_can_be_a_sale():
    forever = 20 * 1.05 / 0.16
    assert discount([10, 20], 0.21, 0.05, sale=300, sale_weight=0.5)[1] == pytest.approx((forever + 300) / 2 / 1.21**2)


def test_dcf_uses_the_peers_multiple_after_a_cut(run):
    dcf = run(growth_effect=0).dcf
    assert dcf.exit_multiple == pytest.approx(12 * 0.8)
    assert run(growth_effect=0, peer={"ev_ebitda": 20}).dcf.equity.mid > dcf.equity.mid
    assert dcf.equity.low < dcf.equity.mid < dcf.equity.high


def test_thin_profit_keeps_the_old_formula(run):
    assert run(ebitda=9, ebit=4, da=5, capex=1).dcf.exit_multiple is None


# --- stakes, sales forecasts, more peers and peers without profit ---


def test_stakes_in_other_companies_are_added_to_the_shares(run):
    without, with_stakes = run(), run(stakes=100)
    assert with_stakes.comps.equity.mid - without.comps.equity.mid == pytest.approx(100)
    assert with_stakes.dcf.equity.mid - without.dcf.equity.mid == pytest.approx(100)
    assert with_stakes.stakes == 100 and without.stakes == 0


@pytest.mark.parametrize(
    "sales, profit, used",
    [
        (-0.03, 0.05, 0.10),  # a part is being sold: last year's growth
        (-0.03, -0.05, -0.03),
        (-0.03, None, -0.03),
        (0.04, 0.05, 0.04),
        (None, 0.05, None),
    ],
)
def test_falling_sales_with_rising_profit_are_not_a_shrinking_business(sales, profit, used):
    figures = PeriodFigures("FY", date(2026, 3, 31), revenue=5500, revenue_prior=5000, operating_income=700, da=100)
    company = CompanyData("X", "X Inc", "", "", "US", "US", "USD", "USD", 9e9, 1, 0, 50, None, figures, expected_growth=sales, profit_growth=profit)
    assert company.expected_growth == (None if used is None else pytest.approx(used))
    assert (SALES_DROP in figures.flags) is (sales != used and used is not None)


def test_a_forecast_above_last_year_is_kept():
    figures = PeriodFigures("FY", date(2026, 3, 31), revenue=4500, revenue_prior=5000, operating_income=700, da=100)
    company = CompanyData("X", "X Inc", "", "", "US", "US", "USD", "USD", 9e9, 1, 0, 50, None, figures, expected_growth=-0.03, profit_growth=0.05)
    assert company.expected_growth == -0.03


def filtered(make_fin, candidates, **changes):
    a = load_assumptions()
    a.learned = None
    fin = make_fin(is_private=False, **changes)
    return fin, a, filter_peers(fin, candidates, a)


@pytest.mark.parametrize("ebitda, by_sales", [(-20, False), (20, True), (90, None)])
def test_peers_without_profit_count_only_for_a_target_with_little_profit(make_fin, make_candidate, inr, ebitda, by_sales):
    normal = [make_candidate(f"P{i}") for i in range(4)]
    loss = make_candidate("LOSS", ev_ebitda=None, ev_revenue=3, ebitda_margin=-0.1)
    tiny = make_candidate("TINY", ev_ebitda=170, ev_revenue=3, ebitda_margin=0.02)
    fin, a, peers = filtered(make_fin, [*normal, loss, tiny], ebitda=ebitda, ebit=ebitda - 18)
    found = {p.ticker: p.by_sales for p in peers.selected}
    if by_sales is None:
        assert "LOSS" not in found and "TINY" not in found
        return
    assert found["LOSS"] is found["TINY"] is by_sales and found["P0"] is False
    comps = value_company(fin, peers, a, inr).comps
    assert comps.multiple_used == ("ev_ebitda" if by_sales else "ev_revenue")
    if by_sales:  # 3 times sales of 500 is 75 times EBITDA of 20, and the others cost 12 times
        assert comps.multiple.high > 40 and comps.multiple.mid == pytest.approx(12, rel=0.05)


def test_an_absurd_sales_multiple_is_left_out(make_fin, make_candidate):
    odd = make_candidate("ODD", ev_ebitda=None, ev_revenue=31)
    _, _, peers = filtered(make_fin, [odd, *(make_candidate(f"P{i}") for i in range(4))], ebitda=-20)
    assert [e.ticker for e in peers.excluded] == ["ODD"]


def test_foreign_peers_fill_up_to_ten_without_lowering_confidence(make_fin, make_candidate):
    home = [make_candidate(f"P{i}") for i in range(6)]
    _, _, peers = filtered(make_fin, [*home, *(make_candidate(f"US{i}", "US") for i in range(6))])
    assert len(peers.selected) == 10 and peers.confidence == "High"
    assert "4 of 10 peers are listed outside IN" in peers.warnings[0]
