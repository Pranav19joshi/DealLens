"""Stage 4: financials and peers in, valuation out. Never receives the asking price."""

from deallens.engine.blend import blend, midpoint_gap, mix
from deallens.engine.comps import value_comps
from deallens.engine.dcf import value_dcf
from deallens.engine.learned import has_profit, value_learned
from deallens.engine.wacc import compute_wacc
from deallens.schemas import (
    ODD_PROFIT,
    Assumptions,
    AssumptionsUsed,
    CompsResult,
    Confidence,
    DoubtSettings,
    Financials,
    MarketRates,
    Overrides,
    PeerSet,
    PeerSettings,
    Range,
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


def find_doubts(fin: Financials, comps: CompsResult, claims: float, settings: DoubtSettings) -> list[str]:
    """What made values miss the market in our test. Whether comps and DCF agree did not."""
    growth = fin.past_growth if fin.expected_growth is None else fin.expected_growth
    checks = {
        "High debt makes the value of the shares very sensitive to small mistakes": claims
        > settings.debt_share * comps.enterprise_value.mid,
        "EBITDA is thin compared with sales": fin.ebitda is not None and fin.ebitda < settings.ebitda_margin * fin.revenue,
        "Peer multiples are widely spread": comps.multiple.high > settings.multiple_spread * comps.multiple.low,
        "Very fast growth is hard to value": growth is not None and growth > settings.growth_above,
        "Shrinking sales are hard to value": growth is not None and growth < settings.growth_below,
        "The profit figures disagree with each other": ODD_PROFIT in fin.flags,
    }
    return [text for text, applies in checks.items() if applies]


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
    # Associates' profit isn't in EBITDA, so what they are worth comes on top.
    stakes = fin.stakes or 0
    claims = net_debt + minority - stakes

    # The learned prices were fitted without stakes, so they already hold the usual amount.
    comps = value_comps(fin, peers.selected, peers.primary_multiple, claims, assumptions.comps)
    wacc, wacc_warnings = compute_wacc(fin, peers.selected, market, assumptions.wacc)
    learned = value_learned(fin, peers.selected, net_debt + minority, assumptions.learned, assumptions.comps)
    dcf_fin, dcf_settings = fin, assumptions.dcf
    if overrides.discount_rate is not None:
        wacc = wacc.model_copy(update={"wacc": overrides.discount_rate})
    if overrides.ebit_margin is not None:
        dcf_fin = fin.model_copy(update={"ebit": fin.revenue * overrides.ebit_margin})
    if overrides.terminal_growth is not None:
        dcf_settings = dcf_settings.model_copy(
            update={"terminal_growth": {**dcf_settings.terminal_growth, fin.currency: overrides.terminal_growth}}
        )
    peer_multiple = comps.multiple.mid if comps and comps.multiple_used == "ev_ebitda" else None
    dcf, dcf_warnings = value_dcf(dcf_fin, wacc, claims, dcf_settings, overrides.growth, peer_multiple)
    # WACC warnings only matter when the DCF used it.
    warnings += (wacc_warnings if dcf else []) + dcf_warnings

    blended = None
    if comps is None:
        confidence = Confidence.LOW
        warnings.append("No usable peer multiples, so there is no blended value")
    else:
        blended, disagree = blend(comps.equity, dcf.equity if dcf else None, assumptions.blend)
        if disagree:
            warnings.append("Comps and DCF midpoints are far apart")
        methods = blended
        if learned and (share := assumptions.blend.learned_weight):
            blended = mix(learned, methods, share)
        if fin.ebitda is None:
            confidence = Confidence.LOW
            warnings.append("Profit isn't known, so the value comes from sales alone and can be far off")
        if assumptions.doubts:
            doubts = find_doubts(fin, comps, claims, assumptions.doubts)
            far = assumptions.doubts.learned_gap
            if learned and far and not methods.mid / far < learned.mid < methods.mid * far:
                doubts.append("Prices learned from many listed companies give a very different value")
            for _ in doubts:
                confidence = confidence.lowered()
            warnings += doubts
            if fin.is_private and confidence is Confidence.HIGH:
                confidence = Confidence.MEDIUM
                warnings.append("The accuracy test only covered listed companies, so confidence is never High for a private one")
        elif disagree:
            confidence = Confidence.LOW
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

    limit = assumptions.comps.max_debt_share
    if blended and limit is not None and claims > limit * comps.enterprise_value.mid:
        confidence = Confidence.LOW
        if learned and assumptions.blend.learned_weight and has_profit(fin.net_income, fin.revenue):
            blended = learned
            warnings.append("Debt is very large, so the value comes only from what profitable listed companies cost")
        else:
            blended = None
            warnings.append("Debt is too large next to the value of the business, so what is left for the shares can't be valued reliably")

    typical = assumptions.doubts.typical_error[confidence.value] if assumptions.doubts and blended else None
    if typical and blended.mid > 0:
        # The range should hold the market price about half of the time, as it did in the test.
        blended = Range(
            low=min(blended.low, blended.mid / (1 + typical)), mid=blended.mid, high=max(blended.high, blended.mid * (1 + typical))
        )

    return Valuation(
        assumptions=AssumptionsUsed(settings=assumptions, market=market),
        overrides=overrides,
        net_debt=net_debt,
        minority_interest=minority,
        stakes=stakes,
        peer_count=len(peers.selected),
        comps=comps,
        dcf=dcf,
        ml_model=learned,
        blended=blended,
        confidence=confidence,
        typical_error=typical,
        warnings=warnings,
    )
