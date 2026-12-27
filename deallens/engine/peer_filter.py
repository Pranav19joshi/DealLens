"""Stage 3a: turn fetched candidates into the final peer set."""

from deallens.engine.comps import choose_multiple, growth_pair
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


def _usable(ev_ebitda: float | None, settings: PeerSettings) -> bool:
    return ev_ebitda is not None and settings.min_ev_ebitda <= ev_ebitda <= settings.max_ev_ebitda


def _problem(c: PeerCandidate, multiple: Multiple, settings: PeerSettings, by_sales: bool) -> str | None:
    if c.fetch_error:
        return f"Could not fetch: {c.fetch_error}"
    if c.is_bank_or_insurer:
        return "Bank or insurer"
    if c.unrelated:
        return f"Different business: {c.unrelated}"
    ev_ebitda, ev_revenue = c.peer.ev_ebitda, c.peer.ev_revenue
    if by_sales and settings.max_ev_revenue is not None and not _usable(ev_ebitda, settings):
        # A company without real profit yet can still show what its kind of sales is worth.
        if ev_revenue is None or not 0 < ev_revenue <= settings.max_ev_revenue:
            return "EV/EBITDA and EV/Revenue are missing or out of range"
        return None
    if ev_ebitda is None:
        return "EV/EBITDA is missing"
    if not settings.min_ev_ebitda <= ev_ebitda <= settings.max_ev_ebitda:
        return f"EV/EBITDA of {ev_ebitda:.1f}x is out of range"
    if multiple == "ev_revenue" and (c.peer.ev_revenue is None or c.peer.ev_revenue <= 0):
        return "EV/Revenue is missing or not positive"
    return None


def _distance(c: PeerCandidate, fin: Financials) -> tuple[int, float]:
    """How unlike the target a peer is. Peers with fewer comparable metrics rank last."""
    gaps = []
    if pair := growth_pair(c.peer, fin):
        gaps.append(abs(pair[0] - pair[1]))
    if c.peer.ebitda_margin is not None and fin.ebitda is not None:
        gaps.append(abs(c.peer.ebitda_margin - fin.ebitda / fin.revenue))
    return 2 - len(gaps), sum(gaps)


def _similar_size(c: PeerCandidate, settings: PeerSettings) -> bool:
    """By yearly sales. Market value would leak the market's answer into ours, and private companies have none."""
    ratio = c.revenue_vs_target
    return bool(settings.mix and ratio) and max(ratio, 1 / ratio) <= settings.mix.size_range


def _pick(ranked: list[PeerCandidate], settings: PeerSettings) -> list[PeerCandidate]:
    """The best peers of each kind, from a list that starts with the most similar ones."""
    mix = settings.mix
    if mix is None:
        return ranked[: settings.max_count]
    chosen: list[PeerCandidate] = []
    by_similarity = ranked

    def add(count: int, fits) -> None:
        chosen.extend([c for c in ranked if c not in chosen and fits(c)][: max(count, 0)])

    def same(c: PeerCandidate) -> bool:
        return c.peer.business == "same"

    add(mix.same_business, same)
    add(mix.similar_size, lambda c: same(c) and _similar_size(c, settings))
    # Neighbouring businesses get few places, unless there would be too few peers. Similar sizes go first.
    ranked = sorted(ranked, key=lambda c: not _similar_size(c, settings))
    add(mix.close_business, lambda c: not same(c))
    ranked = by_similarity
    add(settings.max_count - len(chosen), same)
    add(settings.min_count - len(chosen), lambda c: True)
    return [c for c in ranked if c in chosen][: settings.max_count]


def filter_peers(
    fin: Financials, candidates: list[PeerCandidate], assumptions: Assumptions
) -> PeerSet:
    settings = assumptions.peers
    multiple = choose_multiple(fin, assumptions.comps)
    aim = settings.aim_count or settings.min_count
    by_sales = multiple == "ev_revenue" or (fin.ebitda or 0) < assumptions.comps.sales_peers_below * fin.revenue
    excluded: list[ExcludedPeer] = []
    warnings: list[str] = []

    def exclude(c: PeerCandidate, reason: str) -> None:
        excluded.append(ExcludedPeer(ticker=c.peer.ticker, reason=reason))

    valid: list[PeerCandidate] = []
    for c in candidates:
        if reason := _problem(c, multiple, settings, by_sales):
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
    # The same business always comes before a neighbouring one.
    ranked = sorted(unique, key=lambda c: (c.peer.business != "same", _distance(c, fin)))
    domestic = [c for c in ranked if c.peer.listing_country == fin.country]
    foreign = [c for c in ranked if c.peer.listing_country != fin.country]

    # Investors pay more for growth, so a much faster or slower grower distorts the multiple.
    if settings.max_growth_gap is not None:

        def growth_gap(c: PeerCandidate) -> float:
            pair = growth_pair(c.peer, fin)
            return abs(pair[0] - pair[1]) if pair else 0

        # Neighbouring businesses go first, then the largest gaps.
        for c in sorted(domestic, key=lambda c: (c.peer.business == "same", -growth_gap(c))):
            if len(domestic) <= aim:
                break
            if growth_gap(c) <= settings.max_growth_gap:
                continue
            domestic.remove(c)
            theirs, ours = growth_pair(c.peer, fin)
            exclude(c, f"Revenue growth of {theirs:.0%} is far from the target's {ours:.0%}")

    confidence = Confidence.HIGH
    chosen = _pick(domestic, settings)
    for c in domestic:
        if c not in chosen:
            exclude(c, "Closer peers were available")

    # Foreign peers only fill the gap that is left.
    enough = len(chosen) >= settings.min_count
    needed = max(aim - len(chosen), 0)
    added = foreign[:needed]
    chosen += added
    for c in foreign[needed:]:
        exclude(c, "Enough closer or same-country peers")
    if added:
        if not enough:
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
        by_its_sales = multiple == "ev_ebitda" and not _usable(c.peer.ev_ebitda, settings)
        update = {"flags": flags, "similar_size": _similar_size(c, settings), "by_sales": by_its_sales}
        selected.append(c.peer.model_copy(update=update))

    return PeerSet(
        primary_multiple=multiple,
        confidence=confidence,
        selected=selected,
        excluded=excluded,
        warnings=warnings,
    )
