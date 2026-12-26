import pytest

from deallens.engine.validate import validate


@pytest.mark.parametrize("revenue", [None, 0, -5])
def test_bad_revenue_blocks(make_fin, assumptions, revenue):
    assert not validate(make_fin(revenue=revenue), assumptions.validation).ok


def test_clean_numbers_pass(make_fin, assumptions):
    result = validate(make_fin(), assumptions.validation)
    assert result.ok and result.warnings == []


def test_ebitda_mismatch_warns(make_fin, assumptions):
    # Allowed gap is max(2% of 95, 0.25% of 500) = 1.9; the gap is 5.
    result = validate(make_fin(ebitda=95), assumptions.validation)
    assert result.ok and "EBITDA differs" in result.warnings[0]


def test_no_false_alarm_near_break_even(make_fin, assumptions):
    # A gap of 1 is large against EBITDA of 2, but under 0.25% of revenue (1.25).
    result = validate(make_fin(ebitda=2, ebit=-17, da=18), assumptions.validation)
    assert result.warnings == []


def test_profit_order_warnings(make_fin, assumptions):
    low_gross = validate(make_fin(gross_profit=80), assumptions.validation)
    assert "Gross profit is below EBITDA" in low_gross.warnings[0]
    below_ebit = validate(make_fin(ebitda=70, da=None), assumptions.validation)
    assert below_ebit.warnings == ["EBITDA is below EBIT"]


def test_missing_gross_profit_is_flagged_not_warned(make_fin, assumptions):
    result = validate(make_fin(gross_profit=None), assumptions.validation)
    assert result.ok and result.warnings == []
    assert "gross_profit is missing" in result.flags
