"""EV/EBITDA learned from hundreds of listed companies. evals/learn.py fits the model; this only applies it."""

from collections import Counter
from math import exp, log

from deallens.schemas import CompsSettings, Financials, LearnedModel, Peer, Range


def features(
    growth: float | None, past: float | None, margin: float, da_share: float, capex_to_da: float,
    debt_to_ebitda: float, income_share: float, country: str,
) -> list[float]:  # fmt: skip
    """Limits keep one odd figure from deciding the value."""

    def within(value: float, low: float, high: float) -> float:
        return min(max(value, low), high)

    past = 0.07 if past is None else past
    return [
        within(past if growth is None else growth, -0.15, 0.40),
        within(past, -0.15, 0.40),
        within(margin, 0, 0.70),
        within(da_share, 0, 1),
        within(capex_to_da, 0, 6),
        within(debt_to_ebitda, -3, 8),
        within(income_share, -1, 1.5),
        float(country == "IN"),
        float(country == "US"),
    ]


def industry_level(model: LearnedModel, industry: str, country: str) -> float:
    """The usual log multiple. Few companies in an industry pull it less far from the wider average."""
    level = model.countries.get(country, model.average)
    for key in (industry, f"{country}|{industry}"):
        total, count = model.industries.get(key, (0.0, 0))
        level = (total + model.shrink * level) / (count + model.shrink)
    return level


def predict(model: LearnedModel, row: list[float], level: float) -> float:
    return model.average + sum(
        w * (x - m) / s for w, x, m, s in zip(model.weights, [*row, level], model.means, model.spreads, strict=True)
    )


def main_industry(fin: Financials, peers: list[Peer]) -> str:
    """A private company takes the most common industry of the companies in the same business."""
    if fin.industry:
        return fin.industry
    known = [p.industry for p in peers if p.industry and p.business == "same"] or [p.industry for p in peers if p.industry]
    return Counter(known).most_common(1)[0][0] if known else ""


def value_learned(
    fin: Financials, peers: list[Peer], claims: float, model: LearnedModel | None, settings: CompsSettings
) -> Range | None:
    """The value of the shares, with a range that held half of the companies in the test."""
    if model is None or not fin.ebitda or fin.ebitda < settings.min_ebitda_margin * fin.revenue:
        return None
    da = fin.da or 0
    row = features(
        fin.expected_growth, fin.past_growth, fin.ebitda / fin.revenue, da / fin.ebitda,
        fin.capex / da if fin.capex is not None and da else 1.0, claims / fin.ebitda,
        (fin.net_income or 0) / fin.ebitda, fin.country,
    )  # fmt: skip
    middle = predict(model, row, industry_level(model, main_industry(fin, peers), fin.country))
    discount = 1 - (settings.dlom_private if fin.is_private else settings.dlom_public)

    def equity(log_multiple: float) -> float:
        value = exp(log_multiple) * fin.ebitda - claims
        return value * discount if value > 0 else value

    return Range(low=equity(middle - model.half_range), mid=equity(middle), high=equity(middle + model.half_range))
