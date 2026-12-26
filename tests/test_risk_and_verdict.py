import pytest

from deallens.engine.risk_tier import ratio_flags, risk_tier
from deallens.engine.valuation import value_company
from deallens.engine.verdict import decide
from deallens.engine.peer_filter import filter_peers
from deallens.schemas import QualFlag, Range, RiskSettings, VerdictSettings


def flags(fin):
    found, notes = ratio_flags(fin, RiskSettings())
    return {f.metric: f.severity for f in found}, notes


@pytest.fixture
def healthy(make_fin):
    def make(**changes):
        return make_fin(**{"ebitda_prior": 76, "fcf": 40, **changes})

    return make


def test_healthy_company_has_no_flags(healthy):
    assert flags(healthy()) == ({}, [])


@pytest.mark.parametrize(
    "changes, expected",
    [
        ({"total_debt": 300}, {}),  # net debt exactly 3x
        ({"total_debt": 301}, {"Net debt / EBITDA": "medium"}),
        ({"total_debt": 481}, {"Net debt / EBITDA": "high"}),
        ({"total_debt": 10, "cash": 500}, {}),
        ({"interest_expense": 24}, {}),  # exactly 3x
        ({"interest_expense": 25}, {"EBIT / interest": "medium"}),
        ({"interest_expense": 60}, {"EBIT / interest": "high"}),
        ({"interest_expense": 0}, {}),
        ({"ebitda_prior": 90}, {"EBITDA margin drop": "medium"}),
        ({"ebitda_prior": 110}, {"EBITDA margin drop": "high"}),
        ({"fcf": 20}, {"FCF / net income": "medium"}),
        ({"fcf": -1}, {"FCF / net income": "high"}),
        ({"net_income": -5, "fcf": 3}, {"Net loss": "medium"}),
    ],
)
def test_ratio_limits(healthy, changes, expected):
    assert flags(healthy(**changes))[0] == expected


def test_debt_with_negative_ebitda_is_high_risk_not_a_negative_ratio(healthy):
    found, _ = flags(healthy(ebitda=-10, ebit=-28))
    assert found["Net debt / EBITDA"] == "high" and found["EBIT / interest"] == "high"


def test_net_cash_with_negative_ebitda_is_not_a_debt_risk(healthy):
    assert "Net debt / EBITDA" not in flags(healthy(ebitda=-10, cash=500))[0]


def test_missing_figures_give_notes(healthy):
    fin = healthy(total_debt=None, interest_expense=None, ebitda_prior=None, net_income=None)
    assert flags(fin)[0] == {} and len(flags(fin)[1]) == 4


def test_tier(healthy):
    def text(severity, verified=True):
        return QualFlag(category="legal", severity=severity, summary="", quote="", source="", verified=verified)

    assert risk_tier([], []) == "Low"
    assert risk_tier([], [text("medium")] * 2) == "Low"
    assert risk_tier([], [text("medium")] * 3) == "Medium"
    assert risk_tier([], [text("high")]) == "Medium"
    assert risk_tier([], [text("high")] * 2) == "High"
    assert risk_tier([], [text("high", verified=False)] * 5) == "Low"


@pytest.fixture
def valuation(make_fin, make_candidate, assumptions, inr):
    fin = make_fin()
    peers = filter_peers(fin, [make_candidate(f"P{i}") for i in range(6)], assumptions)
    base = value_company(fin, peers, assumptions, inr)
    return base.model_copy(update={"blended": Range(low=800, mid=1000, high=1300)})


def verdict(price, valuation, tier="Low"):
    return decide(price, valuation, tier, VerdictSettings(), 4)


@pytest.mark.parametrize(
    "price, names",
    [
        (849, ("Strong Buy", "Buy with Protections", "Potential Value Trap")),
        (850, ("Fair Deal / Negotiate", "Negotiate Down", "Hard Pass")),
        (1150, ("Fair Deal / Negotiate", "Negotiate Down", "Hard Pass")),
        (1151, ("Overpriced", "Hard Pass", "Hard Pass")),
    ],
)
def test_matrix_and_its_limits(valuation, price, names):
    assert tuple(verdict(price, valuation, t).verdict for t in ("Low", "Medium", "High")) == names


@pytest.mark.parametrize(
    "price, tier, offer",
    [
        (1100, "Low", (800, 1000)),
        (1100, "Medium", (800, 900)),
        (700, "Low", (700, 700)),  # never above the asking price
        (700, "High", (700, 700)),
        (1100, "High", (None, None)),  # Hard Pass
    ],
)
def test_offers(valuation, price, tier, offer):
    v = verdict(price, valuation, tier)
    assert (v.offer_low, v.offer_high) == (offer[0], pytest.approx(offer[1]) if offer[1] else None)


def test_special_verdicts(valuation):
    assert verdict(None, valuation).verdict == "Valuation Only"
    for change in ({"peer_count": 3}, {"blended": None}, {"blended": Range(low=-5, mid=0, high=5)}):
        assert verdict(900, valuation.model_copy(update=change)).verdict == "Manual Review"


def test_low_confidence_is_mentioned(valuation):
    low = valuation.model_copy(update={"confidence": "Low"})
    low.confidence = type(valuation.confidence)("Low")
    assert "confidence" in " ".join(verdict(900, low).reasons).lower()


# --- the step 3 valuation fixes, which the frozen test config leaves off ---


def test_peers_with_very_different_growth_are_dropped_while_six_remain(make_fin, make_candidate, assumptions):
    assumptions.peers.max_growth_gap = 0.10  # the target grows 17.6%
    near = [make_candidate(f"N{i}", growth=0.15) for i in range(5)]
    far = [make_candidate("FAR", growth=0.40), make_candidate("FARTHER", growth=0.60)]
    result = filter_peers(make_fin(), near + far, assumptions)
    assert {p.ticker for p in result.selected} == {"N0", "N1", "N2", "N3", "N4", "FAR"}
    assert result.excluded[0].ticker == "FARTHER" and "60%" in result.excluded[0].reason


def test_capex_moves_to_a_normal_level_by_year_five(make_fin, make_candidate, assumptions, inr):
    assumptions.dcf.terminal_capex_to_da = 1.1
    fin = make_fin(capex=60)
    peers = filter_peers(fin, [make_candidate(f"P{i}") for i in range(6)], assumptions)
    dcf = value_company(fin, peers, assumptions, inr).dcf
    assert dcf.years[0].capex / dcf.years[0].revenue == pytest.approx(60 / 500)
    assert dcf.years[2].capex / dcf.years[2].revenue == pytest.approx((60 / 500 + 1.1 * 18 / 500) / 2)
    assert dcf.years[4].capex == pytest.approx(1.1 * dcf.years[4].da)


def test_spread_out_peers_lower_confidence(make_fin, make_candidate, assumptions, inr):
    peers = [make_candidate(f"P{i}", ev_ebitda=m) for i, m in enumerate((5, 6, 7, 14, 20, 24))]
    before = value_company(make_fin(), filter_peers(make_fin(), peers, assumptions), assumptions, inr)
    assumptions.comps.max_multiple_spread = 2.0
    after = value_company(make_fin(), filter_peers(make_fin(), peers, assumptions), assumptions, inr)
    assert "Peer multiples are widely spread" in after.warnings
    assert after.confidence == before.confidence.lowered()
