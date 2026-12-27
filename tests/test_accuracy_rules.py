"""The rules added after testing against market prices. The frozen test config has them switched off."""

from math import exp

import pytest

from deallens.config import load_assumptions
from deallens.engine.dcf import discount
from deallens.engine.peer_filter import filter_peers
from deallens.engine.valuation import value_company
from deallens.schemas import ODD_PROFIT


@pytest.fixture
def run(make_fin, make_candidate, inr):
    def _run(growth_effect=1.0, peer=None, **changes):
        a = load_assumptions()
        a.comps.growth_effect = growth_effect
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
