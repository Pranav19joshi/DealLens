"""Stage 2 checks on the financials."""

from dataclasses import dataclass, field

from deallens.schemas import Financials, ValidationSettings

NULLABLE_FIELDS = (
    "revenue_prior",
    "gross_profit",
    "ebitda",
    "ebitda_prior",
    "ebit",
    "da",
    "interest_expense",
    "tax_rate",
    "net_income",
    "capex",
    "working_capital_change",
    "fcf",
    "total_debt",
    "cash",
)


@dataclass
class ValidationResult:
    errors: list[str] = field(default_factory=list)  # block the run
    warnings: list[str] = field(default_factory=list)  # shown on the confirm screen
    flags: list[str] = field(default_factory=list)  # missing values

    @property
    def ok(self) -> bool:
        return not self.errors


def validate(fin: Financials, settings: ValidationSettings) -> ValidationResult:
    result = ValidationResult()

    if fin.revenue is None:
        result.errors.append("Revenue is missing")
    elif fin.revenue <= 0:
        result.errors.append("Revenue is zero or negative")

    if None not in (fin.ebitda, fin.ebit, fin.da):
        gap = abs(fin.ebitda - (fin.ebit + fin.da))
        allowed = max(
            settings.ebitda_tolerance_pct_ebitda * abs(fin.ebitda),
            settings.ebitda_tolerance_pct_revenue * abs(fin.revenue or 0),
        )
        if gap > allowed:
            result.warnings.append(f"EBITDA differs from EBIT + D&A by {gap:,.2f}")

    if None not in (fin.gross_profit, fin.ebitda) and fin.gross_profit < fin.ebitda:
        result.warnings.append(
            "Gross profit is below EBITDA; this can be valid when depreciation sits inside COGS"
        )
    if None not in (fin.ebitda, fin.ebit) and fin.ebitda < fin.ebit:
        result.warnings.append("EBITDA is below EBIT")

    result.flags = [f"{name} is missing" for name in NULLABLE_FIELDS if getattr(fin, name) is None]
    return result
