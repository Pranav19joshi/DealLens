"""Valuation from peer multiples."""

from math import exp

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


def growth_pair(peer: Peer, fin: Financials) -> tuple[float, float] | None:
    """Peer and target growth: expected when both have a forecast, otherwise last year's."""
    if peer.expected_growth is not None and fin.expected_growth is not None:
        return peer.expected_growth, fin.expected_growth
    if peer.growth is not None and fin.past_growth is not None:
        return peer.growth, fin.past_growth
    return None


def _for_growth(multiple: float, peer: Peer, fin: Financials, settings: CompsSettings) -> float:
    """The multiple this peer would have if it grew as fast as the target."""
    pair = growth_pair(peer, fin)
    if pair is None or not settings.growth_effect:
        return multiple
    limit = settings.max_growth_effect_gap
    return multiple * exp(settings.growth_effect * min(max(pair[1] - pair[0], -limit), limit))


def _margin_cut(peer: Peer, settings: CompsSettings) -> float:
    """Sales are worth less when little profit comes from them, and a sales multiple is used only for thin EBITDA."""
    if not settings.thin_margin_effect or (peer.ebitda_margin or 0) <= settings.min_ebitda_margin:
        return 1
    return (settings.min_ebitda_margin / peer.ebitda_margin) ** settings.thin_margin_effect


def value_comps(
    fin: Financials,
    peers: list[Peer],
    multiple_used: Multiple,
    net_debt: float,
    settings: CompsSettings,
) -> CompsResult | None:
    def multiple_of(p: Peer) -> float | None:
        if multiple_used == "ev_revenue":
            if p.ev_revenue is None:
                return None
            return _for_growth(p.ev_revenue, p, fin, settings) * (_margin_cut(p, settings) if fin.ebitda is not None else 1)
        if not p.by_sales:
            return None if p.ev_ebitda is None else _for_growth(p.ev_ebitda, p, fin, settings)
        # What the target would cost for its sales, written as a multiple of its EBITDA.
        return _for_growth(p.ev_revenue, p, fin, settings) * fin.revenue / fin.ebitda

    multiples = [m for p in peers if (m := multiple_of(p)) is not None]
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
