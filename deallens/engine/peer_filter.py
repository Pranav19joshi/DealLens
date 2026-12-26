"""Stage 3a: turn fetched candidates into the final peer set."""

from deallens.engine.comps import choose_multiple
from deallens.schemas import (
    Assumptions,
    Confidence,
    ExcludedPeer,
    Financials,
    Multiple,
    PeerCandidate,
    PeerSet,
    PeerSettings,
)


def _problem(c: PeerCandidate, multiple: Multiple, settings: PeerSettings) -> str | None:
    if c.fetch_error:
        return f"Could not fetch: {c.fetch_error}"
    if c.is_bank_or_insurer:
        return "Bank or insurer"
    ev_ebitda = c.peer.ev_ebitda
    if ev_ebitda is None:
        return "EV/EBITDA is missing"
    if not settings.min_ev_ebitda <= ev_ebitda <= settings.max_ev_ebitda:
        return f"EV/EBITDA of {ev_ebitda:.1f}x is out of range"
    if multiple == "ev_revenue" and (c.peer.ev_revenue is None or c.peer.ev_revenue <= 0):
        return "EV/Revenue is missing or not positive"
    return None


def _distance(c: PeerCandidate, growth: float | None, margin: float | None) -> tuple[int, float]:
    """How unlike the target a peer is. Peers with fewer comparable metrics rank last."""
    pairs = [(c.peer.growth, growth), (c.peer.ebitda_margin, margin)]
    gaps = [abs(a - b) for a, b in pairs if a is not None and b is not None]
    return len(pairs) - len(gaps), sum(gaps)


def filter_peers(
    fin: Financials, candidates: list[PeerCandidate], assumptions: Assumptions
) -> PeerSet:
    settings = assumptions.peers
    multiple = choose_multiple(fin, assumptions.comps)
    excluded: list[ExcludedPeer] = []
    warnings: list[str] = []

    def exclude(c: PeerCandidate, reason: str) -> None:
        excluded.append(ExcludedPeer(ticker=c.peer.ticker, reason=reason))

    valid: list[PeerCandidate] = []
    for c in candidates:
        if reason := _problem(c, multiple, settings):
            exclude(c, reason)
        else:
            valid.append(c)

    # One listing per company, its home listing when that one is usable.
    by_company: dict[str, PeerCandidate] = {}
    for c in sorted(valid, key=lambda c: c.peer.listing_country != c.home_country):
        if c.company_id in by_company:
            exclude(c, f"Same company as {by_company[c.company_id].peer.ticker}")
        else:
            by_company[c.company_id] = c

    growth = fin.revenue / fin.revenue_prior - 1 if (fin.revenue_prior or 0) > 0 else None
    margin = fin.ebitda / fin.revenue if fin.ebitda is not None else None
    unique = [c for c in valid if by_company[c.company_id] is c]
    ranked = sorted(unique, key=lambda c: _distance(c, growth, margin))
    domestic = [c for c in ranked if c.peer.listing_country == fin.country]
    foreign = [c for c in ranked if c.peer.listing_country != fin.country]

    # Investors pay more for growth, so a much faster or slower grower distorts the multiple.
    if growth is not None and settings.max_growth_gap is not None:

        def growth_gap(c: PeerCandidate) -> float:
            return 0 if c.peer.growth is None else abs(c.peer.growth - growth)

        for c in sorted(domestic, key=growth_gap, reverse=True):
            if len(domestic) <= settings.min_count or growth_gap(c) <= settings.max_growth_gap:
                break
            domestic.remove(c)
            exclude(c, f"Revenue growth of {c.peer.growth:.0%} is far from the target's {growth:.0%}")

    confidence = Confidence.HIGH
    chosen = domestic[: settings.max_count]
    for c in domestic[settings.max_count :]:
        exclude(c, "Closer peers were available")

    # Foreign peers only fill the gap up to the minimum.
    needed = max(settings.min_count - len(chosen), 0)
    added = foreign[:needed]
    chosen += added
    for c in foreign[needed:]:
        exclude(c, "Enough closer or same-country peers")
    if added:
        confidence = confidence.lowered()
        warnings.append(
            f"{len(added)} of {len(chosen)} peers are listed outside {fin.country}; "
            "multiples can differ between markets"
        )

    if len(chosen) < settings.manual_review_below:
        confidence = Confidence.LOW
        warnings.append(f"Only {len(chosen)} valid peers: manual review needed")
    elif len(chosen) < settings.min_count:
        confidence = confidence.lowered()
        warnings.append(f"Only {len(chosen)} valid peers")

    selected = []
    for c in chosen:
        ratio = c.revenue_vs_target
        flags = list(c.peer.flags)
        if ratio and max(ratio, 1 / ratio) > settings.size_gap_flag:
            flags.append(f"Revenue is {ratio:.2g}x the target's")
        selected.append(c.peer.model_copy(update={"flags": flags}))

    return PeerSet(
        primary_multiple=multiple,
        confidence=confidence,
        selected=selected,
        excluded=excluded,
        warnings=warnings,
    )
