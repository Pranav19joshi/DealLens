"""Discounted cash flow with a 3x3 sensitivity grid."""

from deallens.schemas import DcfResult, DcfSettings, DcfYear, Financials, Range, WaccResult


def _tax_rate(fin: Financials, settings: DcfSettings) -> tuple[float, str | None]:
    if fin.tax_rate is not None and 0 <= fin.tax_rate <= settings.max_reported_tax:
        return fin.tax_rate, None
    reported = "missing" if fin.tax_rate is None else f"{fin.tax_rate:.1%}"
    return settings.default_tax, f"Reported tax rate is {reported}; using {settings.default_tax:.0%}"


def _nwc_pct(fin: Financials, settings: DcfSettings) -> float:
    """The company's own ratio when it is plausible, otherwise the default."""
    if fin.working_capital_change is not None and fin.revenue_prior is not None:
        revenue_change = fin.revenue - fin.revenue_prior
        if revenue_change:
            pct = fin.working_capital_change / revenue_change
            if 0 <= pct <= settings.nwc_pct_max:
                return pct
    return settings.nwc_pct_of_revenue_change


def project(
    fin: Financials,
    start_growth: float,
    g: float,
    tax: float,
    nwc_pct: float,
    end_capex_to_da: float | None = None,
    horizon: int = 5,
) -> list[DcfYear]:
    """Growth fades in a straight line to g by the last year.
    CapEx moves in a straight line to end_capex_to_da x D&A by the last year, if given."""
    ebit_margin = fin.ebit / fin.revenue
    da_pct = fin.da / fin.revenue
    capex_pct = fin.capex / fin.revenue
    years = []
    previous = fin.revenue
    for t in range(1, horizon + 1):
        growth = start_growth + (g - start_growth) * (t - 1) / (horizon - 1)
        revenue = previous * (1 + growth)
        ebit = revenue * ebit_margin
        da = revenue * da_pct
        if end_capex_to_da is None:
            capex = revenue * capex_pct
            if t == horizon:
                capex = max(capex, da)
        else:
            end_pct = da_pct * end_capex_to_da
            capex = revenue * (capex_pct + (end_pct - capex_pct) * (t - 1) / (horizon - 1))
        nwc_change = nwc_pct * (revenue - previous)
        years.append(
            DcfYear(
                year=t,
                growth=growth,
                revenue=revenue,
                ebit=ebit,
                da=da,
                capex=capex,
                nwc_change=nwc_change,
                fcff=ebit * (1 - tax) + da - capex - nwc_change,
            )
        )
        previous = revenue
    return years


def discount(
    fcffs: list[float], wacc: float, g: float, mid_year: bool = False, sale: float = 0, sale_weight: float = 0
) -> tuple[float, float]:
    """Returns enterprise value and the terminal value inside it, both today.
    sale is what the business could be sold for in the last year; sale_weight is its share of the terminal value."""
    earlier = (1 + wacc) ** 0.5 if mid_year else 1  # half a year less to wait for every payment
    explicit = sum(f / (1 + wacc) ** t for t, f in enumerate(fcffs, start=1))
    forever = fcffs[-1] * (1 + g) / (wacc - g)
    terminal = ((1 - sale_weight) * forever + sale_weight * sale) / (1 + wacc) ** len(fcffs)
    return (explicit + terminal) * earlier, terminal * earlier


def value_dcf(
    fin: Financials,
    wacc_result: WaccResult,
    net_debt: float,
    settings: DcfSettings,
    growth_override: float | None = None,
    peer_multiple: float | None = None,
) -> tuple[DcfResult | None, list[str]]:
    """Returns no result, with the reason in the warnings, when a DCF can't be trusted.
    peer_multiple is EV/EBITDA; without it the value after the last year comes from cash flow alone."""
    warnings: list[str] = []

    missing = [name for name in ("ebit", "da", "capex") if getattr(fin, name) is None]
    if missing:
        return None, [f"DCF skipped: {', '.join(missing)} missing"]
    if fin.ebit <= 0:
        return None, ["DCF skipped: EBIT is not positive"]
    if fin.currency not in settings.terminal_growth:
        raise ValueError(f"No terminal growth for {fin.currency}; add it to assumptions.yaml")

    wacc, risk_free = wacc_result.wacc, wacc_result.risk_free
    g = min(settings.terminal_growth[fin.currency], risk_free)
    if wacc - g < settings.min_wacc_minus_g:
        return None, ["DCF skipped: WACC is too close to terminal growth"]

    tax, warning = _tax_rate(fin, settings)
    if warning:
        warnings.append(warning)
    nwc_pct = _nwc_pct(fin, settings)

    # What analysts expect says more about future cash than what last year brought.
    basis = "past" if fin.expected_growth is None else "expected"
    growth = fin.past_growth if fin.expected_growth is None else fin.expected_growth
    if growth_override is not None:
        start_growth = growth_override
    elif growth is not None:
        start_growth = min(max(growth, settings.growth_min), settings.growth_max)
    else:
        start_growth = g
        warnings.append("No prior-year revenue; growth starts at the terminal rate")

    end_capex = settings.terminal_capex_to_da
    if end_capex is not None and fin.da > 0 and fin.capex > 2 * fin.da:
        warnings.append(
            f"CapEx is {fin.capex / fin.da:.1f}x D&A; the DCF assumes it falls to {end_capex:g}x by year {settings.years}"
        )
    years = project(fin, start_growth, g, tax, nwc_pct, end_capex, settings.years)
    if years[-1].fcff <= 0:
        return None, warnings + [f"DCF skipped: year {settings.years} cash flow is not positive"]
    exit_multiple = peer_multiple * (1 - settings.exit_cut) if peer_multiple and settings.exit_weight else None

    def present_value(years: list[DcfYear], w: float, cell_g: float) -> tuple[float, float]:
        sale = exit_multiple * (years[-1].ebit + years[-1].da) if exit_multiple else 0
        return discount(
            [y.fcff for y in years], w, cell_g, settings.mid_year, sale, settings.exit_weight if exit_multiple else 0
        )

    enterprise_value, terminal = present_value(years, wacc, g)
    if enterprise_value <= 0:
        return None, warnings + ["DCF skipped: enterprise value is not positive"]
    share = terminal / enterprise_value
    if share > settings.terminal_value_warning:
        warnings.append(f"Terminal value is {share:.0%} of the DCF enterprise value")

    grid_wacc = [wacc + step * settings.grid_wacc_step for step in (-1, 0, 1)]
    # Terminal growth never goes above the risk-free rate, in the grid either.
    grid_growth = [min(g + step * settings.grid_growth_step, risk_free) for step in (-1, 0, 1)]

    def cell(w: float, cell_g: float) -> float | None:
        # The tolerance keeps float noise from blanking a cell exactly on the limit.
        if w - cell_g < settings.min_wacc_minus_g - 1e-12:
            return None
        cell_years = project(fin, start_growth, cell_g, tax, nwc_pct, end_capex, settings.years)
        if cell_years[-1].fcff <= 0:
            return None
        return present_value(cell_years, w, cell_g)[0] - net_debt

    grid = [[cell(w, cell_g) for cell_g in grid_growth] for w in grid_wacc]
    blanks = sum(v is None for row in grid for v in row)
    if blanks:
        warnings.append(
            f"{blanks} of 9 DCF grid cells are blank because WACC is close to growth, "
            "so the DCF range is one-sided"
        )
    mid = enterprise_value - net_debt
    values = [v for row in grid for v in row if v is not None] + [mid]

    return (
        DcfResult(
            wacc=wacc_result,
            tax_rate=tax,
            nwc_pct=nwc_pct,
            terminal_growth=g,
            growth_basis=basis,
            years=years,
            enterprise_value=enterprise_value,
            exit_multiple=exit_multiple,
            terminal_value_share=share,
            grid_wacc=grid_wacc,
            grid_growth=grid_growth,
            grid_equity=grid,
            equity=Range(low=min(values), mid=mid, high=max(values)),
        ),
        warnings,
    )
