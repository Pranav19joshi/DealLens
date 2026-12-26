"""Stage 4: financials and peers in, valuation out. Never receives the asking price."""

from deallens.engine.blend import blend, midpoint_gap
from deallens.engine.comps import value_comps
from deallens.engine.dcf import value_dcf
from deallens.engine.wacc import compute_wacc
from deallens.schemas import (
    Assumptions,
    AssumptionsUsed,
    Confidence,
    Financials,
    MarketRates,
    Overrides,
    PeerSet,
    PeerSettings,
    Valuation,
)


def without_peers(peers: PeerSet, excluded: list[str], settings: PeerSettings) -> PeerSet:
    """The peer set after the user removes some, with confidence lowered to match."""
    kept = [p for p in peers.selected if p.ticker not in excluded]
    if len(kept) == len(peers.selected):
        return peers
    confidence, warnings = peers.confidence, list(peers.warnings)
    if len(kept) < settings.manual_review_below:
        confidence = Confidence.LOW
        warnings.append(f"Only {len(kept)} peers left: manual review needed")
    elif len(kept) < settings.min_count <= len(peers.selected):
        confidence = confidence.lowered()
        warnings.append(f"Only {len(kept)} peers left")
    return peers.model_copy(update={"selected": kept, "confidence": confidence, "warnings": warnings})


def _describe(overrides: Overrides) -> str:
    names = {
        "growth": "revenue growth",
        "discount_rate": "discount rate",
        "terminal_growth": "long-term growth",
        "ebit_margin": "profit margin",
    }
    changed = [label for field, label in names.items() if getattr(overrides, field) is not None]
    if overrides.excluded_peers:
        changed.append("peers")
    return f"Changed by you: {', '.join(changed)}"


def value_company(
    fin: Financials,
    peers: PeerSet,
    assumptions: Assumptions,
    market: MarketRates,
    overrides: Overrides = Overrides(),
) -> Valuation:
    if fin.revenue is None or fin.revenue <= 0:
        raise ValueError("Revenue must be positive; validate the financials first")

    peers = without_peers(peers, overrides.excluded_peers, assumptions.peers)
    warnings = list(peers.warnings)
    if overrides.any:
        warnings.append(_describe(overrides))
    confidence = peers.confidence

    missing = [name for name in ("total_debt", "cash") if getattr(fin, name) is None]
    if missing:
        confidence = confidence.lowered()
        warnings.append(f"{' and '.join(missing)} missing; treated as zero in net debt")
    net_debt = (fin.total_debt or 0) - (fin.cash or 0)

    # Both belong to someone other than the shareholders being bought out.
    minority = fin.minority_interest or 0
    claims = net_debt + minority

    comps = value_comps(fin, peers.selected, peers.primary_multiple, claims, assumptions.comps)
    wacc, wacc_warnings = compute_wacc(fin, peers.selected, market, assumptions.wacc)
    dcf_fin, dcf_settings = fin, assumptions.dcf
    if overrides.discount_rate is not None:
        wacc = wacc.model_copy(update={"wacc": overrides.discount_rate})
    if overrides.ebit_margin is not None:
        dcf_fin = fin.model_copy(update={"ebit": fin.revenue * overrides.ebit_margin})
    if overrides.terminal_growth is not None:
        dcf_settings = dcf_settings.model_copy(
            update={"terminal_growth": {**dcf_settings.terminal_growth, fin.currency: overrides.terminal_growth}}
        )
    dcf, dcf_warnings = value_dcf(dcf_fin, wacc, claims, dcf_settings, overrides.growth)
    # WACC warnings only matter when the DCF used it.
    warnings += (wacc_warnings if dcf else []) + dcf_warnings

    blended = None
    if comps is None:
        confidence = Confidence.LOW
        warnings.append("No usable peer multiples, so there is no blended value")
    else:
        blended, disagree = blend(comps.equity, dcf.equity if dcf else None, assumptions.blend)
        if disagree:
            confidence = Confidence.LOW
            warnings.append("Comps and DCF midpoints are far apart")
        else:
            doubts = []
            gap_limit, spread_limit = assumptions.blend.medium_midpoint_gap, assumptions.comps.max_multiple_spread
            if dcf and gap_limit is not None and midpoint_gap(comps.equity, dcf.equity) > gap_limit:
                doubts.append("Comps and DCF midpoints differ noticeably")
            if spread_limit is not None and comps.multiple.high > spread_limit * comps.multiple.low:
                doubts.append("Peer multiples are widely spread")
            if doubts:
                confidence = confidence.lowered()
                warnings += doubts

    return Valuation(
        assumptions=AssumptionsUsed(settings=assumptions, market=market),
        overrides=overrides,
        net_debt=net_debt,
        minority_interest=minority,
        peer_count=len(peers.selected),
        comps=comps,
        dcf=dcf,
        blended=blended,
        confidence=confidence,
        warnings=warnings,
    )
