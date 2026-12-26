"""Valuation from peer multiples."""

from deallens.schemas import CompsResult, CompsSettings, Financials, Multiple, Peer, Range


def percentile(values: list[float], p: float) -> float:
    """Linear interpolation, the same as Excel's PERCENTILE.INC. p is 0 to 1."""
    if not values:
        raise ValueError("percentile needs at least one value")
    ordered = sorted(values)
    position = (len(ordered) - 1) * p
    below = int(position)
    above = min(below + 1, len(ordered) - 1)
    return ordered[below] + (ordered[above] - ordered[below]) * (position - below)


def choose_multiple(fin: Financials, settings: CompsSettings) -> Multiple:
    """EV/EBITDA, or EV/Revenue when EBITDA is missing, negative or too thin."""
    if fin.ebitda is None or fin.ebitda <= 0:
        return "ev_revenue"
    if fin.ebitda < settings.min_ebitda_margin * fin.revenue:
        return "ev_revenue"
    return "ev_ebitda"


def value_comps(
    fin: Financials,
    peers: list[Peer],
    multiple_used: Multiple,
    net_debt: float,
    settings: CompsSettings,
) -> CompsResult | None:
    multiples = [m for p in peers if (m := getattr(p, multiple_used)) is not None]
    if not multiples:
        return None

    metric = fin.ebitda if multiple_used == "ev_ebitda" else fin.revenue
    dlom = settings.dlom_private if fin.is_private else settings.dlom_public

    def to_equity(ev: float) -> float:
        equity = ev - net_debt
        # A discount on negative equity would wrongly make it look better.
        return equity * (1 - dlom) if equity > 0 else equity

    points = [percentile(multiples, p) for p in (0.25, 0.50, 0.75)]
    evs = [m * metric for m in points]
    equities = [to_equity(ev) for ev in evs]

    def as_range(v: list[float]) -> Range:
        return Range(low=v[0], mid=v[1], high=v[2])

    return CompsResult(
        multiple_used=multiple_used,
        metric=metric,
        multiple=as_range(points),
        enterprise_value=as_range(evs),
        dlom=dlom,
        equity=as_range(equities),
    )
