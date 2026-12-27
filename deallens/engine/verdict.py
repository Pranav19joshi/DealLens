"""Stage 5: the only step that compares the asking price with the valuation."""

from deallens.schemas import Confidence, RiskTier, Valuation, Verdict, VerdictSettings

MATRIX = {
    "cheap": {"Low": "Strong Buy", "Medium": "Buy with Protections", "High": "Potential Value Trap"},
    "fair": {"Low": "Fair Deal / Negotiate", "Medium": "Negotiate Down", "High": "Hard Pass"},
    "expensive": {"Low": "Overpriced", "Medium": "Hard Pass", "High": "Hard Pass"},
}


def decide(
    asking_price: float | None,
    valuation: Valuation,
    tier: RiskTier,
    settings: VerdictSettings,
    min_peers: int,
) -> Verdict:
    fair = valuation.blended
    if valuation.peer_count < min_peers:
        return Verdict(verdict="Manual Review", reasons=["Too few valid peers to trust the value"])
    if fair is None or fair.mid <= 0:
        return Verdict(verdict="Manual Review", reasons=["The shares can't be valued reliably"])
    if asking_price is None:
        return Verdict(verdict="Valuation Only", reasons=["No asking price was given"])

    # Rounding keeps float noise from moving a price that sits exactly on the limit.
    gap = round(asking_price / fair.mid - 1, 9)
    if gap < -settings.fair_band:
        position, reason = "cheap", "The asking price is well below the fair midpoint"
    elif gap <= settings.fair_band:
        position, reason = "fair", "The asking price is close to the fair midpoint"
    else:
        position, reason = "expensive", "The asking price is well above the fair midpoint"
    verdict = MATRIX[position][tier]
    reasons = [reason, f"Risk tier is {tier}"]
    if valuation.confidence is Confidence.LOW:
        reasons.append("Confidence in the valuation is Low, so check it before relying on this verdict")

    offer_low = offer_high = None
    if verdict != "Hard Pass":
        offer_high = min(asking_price, fair.mid * (1 - settings.offer_cut[tier]))
        offer_low = max(min(fair.low, offer_high), 0)
    return Verdict(
        verdict=verdict,
        price_gap_pct=gap,
        margin_of_safety_pct=-gap,
        offer_low=offer_low,
        offer_high=offer_high,
        reasons=reasons,
    )
