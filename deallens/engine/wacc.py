"""Discount rate built from peer betas and peer capital structure."""

from statistics import median

from deallens.schemas import Financials, MarketRates, Peer, WaccResult, WaccSettings


def _cost_of_debt(
    fin: Financials, risk_free: float, settings: WaccSettings
) -> tuple[float, str | None]:
    if fin.total_debt and fin.interest_expense is not None:
        raw = fin.interest_expense / fin.total_debt
        low = risk_free + settings.debt_spread_min
        high = risk_free + settings.debt_spread_max
        return min(max(raw, low), high), None
    default = risk_free + settings.debt_spread_default
    if fin.total_debt == 0:
        return default, None
    return default, "Debt or interest is missing; cost of debt uses the default spread"


def compute_wacc(
    fin: Financials, peers: list[Peer], market: MarketRates, settings: WaccSettings
) -> tuple[WaccResult, list[str]]:
    warnings: list[str] = []
    tax = settings.statutory_tax

    ratios = [p.debt_to_equity for p in peers if p.debt_to_equity is not None]
    if not ratios:
        warnings.append("No peer debt/equity; WACC assumes no debt")
    debt_to_equity = median(ratios) if ratios else 0.0

    # Measured betas are noisy and tend to drift towards the market's 1 (Blume's adjustment).
    # A beta can only be unlevered with that peer's own debt/equity.
    pull = settings.beta_pull
    unlevered = [
        ((1 - pull) * p.beta + pull) / (1 + (1 - tax) * p.debt_to_equity)
        for p in peers
        if p.beta is not None and p.debt_to_equity is not None
    ]
    if not unlevered:
        warnings.append(f"No usable peer beta; unlevered beta set to {settings.default_beta}")
    unlevered_beta = median(unlevered) if unlevered else settings.default_beta
    relevered_beta = unlevered_beta * (1 + (1 - tax) * debt_to_equity)

    risk_free = market.risk_free
    cost_of_equity = risk_free + relevered_beta * market.equity_risk_premium
    if fin.is_private:
        cost_of_equity += settings.private_premium

    cost_of_debt, warning = _cost_of_debt(fin, risk_free, settings)
    if warning:
        warnings.append(warning)

    debt_weight = debt_to_equity / (1 + debt_to_equity)
    wacc = (1 - debt_weight) * cost_of_equity + debt_weight * cost_of_debt * (1 - tax)

    return (
        WaccResult(
            risk_free=risk_free,
            unlevered_beta=unlevered_beta,
            debt_to_equity=debt_to_equity,
            relevered_beta=relevered_beta,
            cost_of_equity=cost_of_equity,
            cost_of_debt=cost_of_debt,
            debt_weight=debt_weight,
            wacc=wacc,
        ),
        warnings,
    )
