"""Stage 1 for tickers: Yahoo data to financials.json."""

from deallens.data.market import CompanyData
from deallens.schemas import LEASES_OUT, Financials, UnitScale

UNITS: dict[str, tuple[UnitScale, float]] = {"INR": ("crore", 1e7), "USD": ("million", 1e6)}


def unit_for(currency: str) -> tuple[UnitScale, float]:
    return UNITS.get(currency, ("million", 1e6))


def financials_from_market(company: CompanyData) -> Financials:
    unit, size = unit_for(company.currency)
    f = company.figures

    def scaled(value: float | None) -> float | None:
        return None if value is None else value / size

    return Financials(
        company_name=company.name,
        business_summary=company.summary,
        industry=company.industry,
        is_private=False,
        # Where the shares trade decides which market prices them.
        country=company.listing_country,
        currency=company.currency,
        unit_scale=unit,
        period_type=f.period_type,
        period_end=f.period_end,
        revenue=scaled(f.revenue),
        revenue_prior=scaled(f.revenue_prior),
        expected_growth=company.expected_growth,
        gross_profit=scaled(f.gross_profit),
        ebitda=scaled(f.ebitda),
        ebitda_prior=scaled(f.ebitda_prior),
        ebit=scaled(f.operating_income),
        da=scaled(f.da),
        interest_expense=scaled(f.interest_expense),
        tax_rate=f.tax_rate,
        net_income=scaled(f.net_income),
        capex=scaled(f.capex),
        working_capital_change=scaled(f.working_capital_change),
        fcf=scaled(f.fcf),
        total_debt=scaled(company.total_debt),
        cash=scaled(company.cash),
        minority_interest=scaled(company.minority_interest),
        stakes=scaled(company.stakes),
        flags=list(f.flags) + [LEASES_OUT] * bool(company.leases_left_out),
    )
