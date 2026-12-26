import ast
from pathlib import Path

import pytest

from deallens.config import load_assumptions, load_market
from deallens.engine.blend import blend
from deallens.engine.comps import choose_multiple, percentile
from deallens.engine.dcf import value_dcf
from deallens.engine.peer_filter import filter_peers
from deallens.engine.valuation import value_company
from deallens.engine.wacc import compute_wacc
from deallens.schemas import Range, Valuation


@pytest.fixture
def peers(make_candidate):
    return [
        make_candidate(f"P{i}", ev_ebitda=10 + i, beta=1 + i / 10, debt_to_equity=i / 10) for i in range(7)
    ]


@pytest.fixture
def run(make_fin, peers, assumptions, inr):
    def _run(candidates=None, market=inr, **changes):
        fin = make_fin(**changes)
        peer_set = filter_peers(fin, peers if candidates is None else candidates, assumptions)
        return value_company(fin, peer_set, assumptions, market)

    return _run


# --- comps ---


def test_percentile_edges():
    assert percentile([7], 0.25) == 7
    assert percentile([4, 1, 3, 2], 0.25) == 1.75


@pytest.mark.parametrize(
    "ebitda, expected",
    [(90, "ev_ebitda"), (10, "ev_ebitda"), (9.99, "ev_revenue"), (-5, "ev_revenue"), (None, "ev_revenue")],
)
def test_multiple_choice(make_fin, assumptions, ebitda, expected):
    assert choose_multiple(make_fin(ebitda=ebitda), assumptions.comps) == expected


def test_discount_only_for_private(run):
    private, public = run().comps.equity.mid, run(is_private=False).comps.equity.mid
    assert private == pytest.approx(0.8 * public)


def test_discount_skipped_when_equity_is_negative(run):
    comps = run(total_debt=5000).comps
    assert comps.equity.mid == pytest.approx(comps.enterprise_value.mid - 4970)


# --- WACC ---


def wacc_of(make_fin, peers, inr, assumptions, **changes):
    return compute_wacc(make_fin(**changes), [c.peer for c in peers], inr, assumptions.wacc)


def test_cost_of_debt_is_clamped(make_fin, peers, inr, assumptions):
    def cost(**changes):
        return wacc_of(make_fin, peers, inr, assumptions, **changes)[0].cost_of_debt

    assert cost(interest_expense=0.1) == pytest.approx(inr.risk_free + 0.01)
    assert cost(interest_expense=40) == pytest.approx(inr.risk_free + 0.08)
    assert cost(total_debt=0, interest_expense=0) == pytest.approx(inr.risk_free + 0.02)


def test_missing_interest_warns(make_fin, peers, inr, assumptions):
    result, warnings = wacc_of(make_fin, peers, inr, assumptions, interest_expense=None)
    assert result.cost_of_debt == pytest.approx(inr.risk_free + 0.02)
    assert "interest is missing" in warnings[0]


def test_no_peer_betas_uses_default(make_fin, make_candidate, inr, assumptions):
    result, warnings = wacc_of(make_fin, [make_candidate("A", beta=None)], inr, assumptions)
    assert result.unlevered_beta == 1.0 and "No usable peer beta" in warnings[0]


# --- DCF ---


def test_growth_is_capped_then_fades(run):
    growth = [y.growth for y in run(revenue_prior=100).dcf.years]
    assert growth == pytest.approx([0.25, 0.20, 0.15, 0.10, 0.05])


def test_missing_prior_revenue_starts_at_terminal_growth(run):
    result = run(revenue_prior=None)
    assert result.dcf.years[0].growth == pytest.approx(0.05)
    assert any("No prior-year revenue" in w for w in result.warnings)


def test_year_five_capex_covers_depreciation(run):
    years = run(capex=5).dcf.years
    assert years[3].capex < years[3].da
    assert years[4].capex == years[4].da


@pytest.mark.parametrize("tax, used", [(0, 0), (0.4, 0.4), (0.55, 0.25), (-0.1, 0.25), (None, 0.25)])
def test_odd_tax_rates(run, tax, used):
    result = run(tax_rate=tax)
    assert result.dcf.tax_rate == used
    assert any("tax rate" in w for w in result.warnings) == (tax != used)


@pytest.mark.parametrize("change, used", [(6, 0.08), (0, 0.0), (60, 0.05), (-6, 0.05), (None, 0.05)])
def test_reported_working_capital_used_only_when_plausible(run, change, used):
    assert run(working_capital_change=change).dcf.nwc_pct == pytest.approx(used)


@pytest.mark.parametrize(
    "changes, reason",
    [
        ({"ebit": -5}, "EBIT is not positive"),
        ({"capex": 200}, "year 5 cash flow"),
        ({"capex": None}, "capex missing"),
    ],
)
def test_skipped_dcf_means_comps_only(run, changes, reason):
    result = run(**changes)
    assert result.dcf is None and result.blended == result.comps.equity
    assert any(reason in w for w in result.warnings)


def test_grid_blanks_cells_too_close_to_growth(make_fin, peers, inr, assumptions):
    wacc, _ = wacc_of(make_fin, peers, inr, assumptions)
    close = wacc.model_copy(update={"wacc": 0.085})  # 3.5% above g
    dcf, warnings = value_dcf(make_fin(), close, 50, assumptions.dcf)
    assert dcf.grid_equity[0][1] is None  # 2.5% above g
    assert dcf.grid_equity[0][0] is not None  # exactly 3% above g
    assert dcf.grid_equity[1][1] == pytest.approx(dcf.equity.mid)
    assert any("grid cells are blank" in w for w in warnings)
    too_close = wacc.model_copy(update={"wacc": 0.079})
    assert value_dcf(make_fin(), too_close, 50, assumptions.dcf)[0] is None


def test_terminal_growth_never_beats_risk_free(run, inr, usd):
    assert max(run().dcf.grid_growth) == pytest.approx(inr.risk_free)
    low = inr.model_copy(update={"bond_yield": 0.05, "default_spread": 0.01})
    assert run(market=low).dcf.terminal_growth == pytest.approx(0.04)
    assert run(market=usd, currency="USD").dcf.terminal_growth == 0.025


# --- blend and the whole valuation ---


def test_blend_flags_far_apart_midpoints(assumptions):
    comps = Range(low=90, mid=100, high=110)
    near, disagree = blend(comps, Range(low=70, mid=80, high=95), assumptions.blend)
    assert near.mid == pytest.approx(92) and not disagree
    assert blend(comps, Range(low=30, mid=50, high=60), assumptions.blend)[1]


def test_far_apart_midpoints_drop_confidence_to_low(run, peers):
    assert run().confidence == "High"
    for c in peers:
        c.peer.ev_ebitda += 30
    assert run().confidence == "Low"


def test_missing_debt_lowers_confidence(run):
    result = run(total_debt=None)
    assert result.net_debt == -30 and result.confidence == "Medium"
    assert any("total_debt missing" in w for w in result.warnings)


def test_no_peers_gives_no_blended_value(run):
    result = run(candidates=[])
    assert result.peer_count == 0 and result.blended is None and result.confidence == "Low"


def test_missing_revenue_is_rejected(make_fin, peers, assumptions, inr):
    peer_set = filter_peers(make_fin(), peers, assumptions)
    with pytest.raises(ValueError, match="Revenue"):
        value_company(make_fin(revenue=None), peer_set, assumptions, inr)


def test_saved_valuation_reproduces_itself(run, make_fin, peers):
    saved = Valuation.model_validate_json(run().model_dump_json())
    used = saved.assumptions
    peer_set = filter_peers(make_fin(), peers, used.settings)
    assert value_company(make_fin(), peer_set, used.settings, used.market) == saved


# --- project rules ---


def test_live_config_loads():
    load_assumptions()
    for currency in ("USD", "INR"):
        load_market(currency)
    with pytest.raises(ValueError, match="No market rates for XYZ"):
        load_market("XYZ")


def test_engine_only_imports_engine_and_schemas():
    engine = Path(__file__).parent.parent / "deallens" / "engine"
    for file in engine.glob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            else:
                continue
            for name in names:
                if name.startswith("deallens"):
                    assert name.startswith(("deallens.engine", "deallens.schemas")), file.name
