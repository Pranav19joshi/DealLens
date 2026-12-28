"""Stage 1 for tickers: Yahoo data to financials.json."""

from deallens.data.market import CompanyData
from deallens.schemas import ELSEWHERE, LEASES_OUT, Financials, UnitScale

UNITS: dict[str, tuple[UnitScale, float]] = {"INR": ("crore", 1e7), "USD": ("million", 1e6)}


def unit_for(currency: str) -> tuple[UnitScale, float]:
    return UNITS.get(currency, ("million", 1e6))


def run_currency(currency: str) -> str:
    """Interest rates and growth limits are only known for some currencies, so others become US dollars."""
    return currency if currency in UNITS else "USD"


def converted(source: str, rate: float) -> str:
    return f"Converted from {source} to US dollars at the latest rate: 1 {source} = {rate:,.4g} USD"


def financials_from_market(company: CompanyData, rate: float = 1.0) -> Financials:
    """rate turns the company's currency into the run's."""
    currency = run_currency(company.currency)
    unit, size = unit_for(currency)
    f = company.figures

    def scaled(value: float | None) -> float | None:
        return None if value is None else value * rate / size

    return Financials(
        company_name=company.name,
        business_summary=company.summary,
        industry=company.industry,
        is_private=False,
        # Where the shares trade decides which market prices them.
        country=company.listing_country,
        currency=currency,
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
        flags=[ELSEWHERE] * (not company.well_tested)
        + [converted(company.currency, rate)] * (currency != company.currency)
        + list(f.flags)
        + [LEASES_OUT] * bool(company.leases_left_out),
    )
