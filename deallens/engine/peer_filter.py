"""Stage 3a: turn fetched candidates into the final peer set."""

from deallens.engine.comps import choose_multiple
from deallens.schemas import (
    Assumptions,
    Confidence,
    ExcludedPeer,
    Financials,
    Multiple,
    Peer,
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


def _growth_pair(peer: Peer, fin: Financials) -> tuple[float, float] | None:
    """Peer and target growth: expected when both have a forecast, otherwise last year's."""
    if peer.expected_growth is not None and fin.expected_growth is not None:
        return peer.expected_growth, fin.expected_growth
    if peer.growth is not None and fin.past_growth is not None:
        return peer.growth, fin.past_growth
    return None


def _distance(c: PeerCandidate, fin: Financials) -> tuple[int, float]:
    """How unlike the target a peer is. Peers with fewer comparable metrics rank last."""
    gaps = []
    if pair := _growth_pair(c.peer, fin):
        gaps.append(abs(pair[0] - pair[1]))
    if c.peer.ebitda_margin is not None and fin.ebitda is not None:
        gaps.append(abs(c.peer.ebitda_margin - fin.ebitda / fin.revenue))
    return 2 - len(gaps), sum(gaps)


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

    unique = [c for c in valid if by_company[c.company_id] is c]
    ranked = sorted(unique, key=lambda c: _distance(c, fin))
    domestic = [c for c in ranked if c.peer.listing_country == fin.country]
    foreign = [c for c in ranked if c.peer.listing_country != fin.country]

    # Investors pay more for growth, so a much faster or slower grower distorts the multiple.
    if settings.max_growth_gap is not None:

        def growth_gap(c: PeerCandidate) -> float:
            pair = _growth_pair(c.peer, fin)
            return abs(pair[0] - pair[1]) if pair else 0

        for c in sorted(domestic, key=growth_gap, reverse=True):
            if len(domestic) <= settings.min_count or growth_gap(c) <= settings.max_growth_gap:
                break
            domestic.remove(c)
            theirs, ours = _growth_pair(c.peer, fin)
            exclude(c, f"Revenue growth of {theirs:.0%} is far from the target's {ours:.0%}")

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
            flags.append(f"Revenue is {ratio:{',.0f' if ratio >= 10 else '.2g'}}x the target's")
        selected.append(c.peer.model_copy(update={"flags": flags}))

    return PeerSet(
        primary_multiple=multiple,
        confidence=confidence,
        selected=selected,
        excluded=excluded,
        warnings=warnings,
    )
