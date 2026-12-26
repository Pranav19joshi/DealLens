"""Ratio flags and the risk tier. The LLM has no say in either."""

from deallens.schemas import Financials, Limits, QualFlag, QuantFlag, RiskSettings, RiskTier


def _above(metric: str, value: float, limits: Limits) -> list[QuantFlag]:
    for severity, limit in (("high", limits.high), ("medium", limits.medium)):
        if value > limit:
            return [QuantFlag(metric=metric, value=value, threshold=limit, severity=severity)]
    return []


def _below(metric: str, value: float, limits: Limits) -> list[QuantFlag]:
    for severity, limit in (("high", limits.high), ("medium", limits.medium)):
        if value < limit:
            return [QuantFlag(metric=metric, value=value, threshold=limit, severity=severity)]
    return []


def ratio_flags(fin: Financials, settings: RiskSettings) -> tuple[list[QuantFlag], list[str]]:
    """Returns the flags, and a note for each check that couldn't be done."""
    flags: list[QuantFlag] = []
    notes: list[str] = []

    if fin.total_debt is None or fin.ebitda is None:
        notes.append("Net debt / EBITDA not checked: figures are missing")
    else:
        net_debt = fin.total_debt - (fin.cash or 0)
        limits = settings.net_debt_to_ebitda
        # Net cash is never a debt risk. Debt with no EBITDA to pay it always is.
        if net_debt > 0 and fin.ebitda <= 0:
            flags.append(
                QuantFlag(metric="Net debt / EBITDA", value=None, threshold=limits.high, severity="high")
            )
        elif net_debt > 0:
            flags += _above("Net debt / EBITDA", net_debt / fin.ebitda, limits)

    if fin.ebit is None or fin.interest_expense is None:
        # Without debt there is no interest to cover.
        if fin.total_debt != 0:
            notes.append("EBIT / interest not checked: figures are missing")
    elif fin.interest_expense > 0:
        flags += _below("EBIT / interest", fin.ebit / fin.interest_expense, settings.interest_cover)

    if fin.ebitda is None or fin.ebitda_prior is None or not (fin.revenue_prior or 0) > 0:
        notes.append("EBITDA margin change not checked: figures are missing")
    else:
        drop = fin.ebitda_prior / fin.revenue_prior - fin.ebitda / fin.revenue
        flags += _above("EBITDA margin drop", drop, settings.margin_drop)

    if fin.net_income is None:
        notes.append("Net income is missing, so profit and cash flow weren't checked")
    elif fin.net_income <= 0:
        flags.append(QuantFlag(metric="Net loss", value=fin.net_income, threshold=0, severity="medium"))
    elif fin.fcf is None:
        notes.append("FCF / net income not checked: free cash flow is missing")
    else:
        flags += _below("FCF / net income", fin.fcf / fin.net_income, settings.fcf_to_net_income)
    return flags, notes


def risk_tier(quant: list[QuantFlag], qual: list[QualFlag]) -> RiskTier:
    """Text flags count only when their quote is verified."""
    severities = [f.severity for f in quant] + [f.severity for f in qual if f.verified]
    high, medium = severities.count("high"), severities.count("medium")
    if high >= 2:
        return "High"
    return "Medium" if high == 1 or medium >= 3 else "Low"
