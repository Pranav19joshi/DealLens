"""Fits the pricing model to the downloaded companies: python -m evals.learn

First it checks the model on companies it wasn't fitted to, then it saves config/pricing_model.json.
"""

import json
import math
import pickle
import random
from datetime import date
from statistics import mean, median

import numpy as np

from deallens.config import CONFIG_DIR
from deallens.data.fx import get_rate
from deallens.data.market import company_id
from deallens.engine.learned import features, has_profit, industry_level, predict
from deallens.schemas import LearnedModel
from evals.collect import STORE
from evals.pick import FOLDER

SHRINK, RIDGE, FOLDS = 3, 20, 10


def kept_ids() -> set[str]:
    """The same company can have another ticker, so go by name."""
    lists = [v for f in FOLDER.glob("companies_*.json") for v in json.loads(f.read_text(encoding="utf-8")).values()]
    return {company_id(c["name"]) for v in lists for c in v["test"] + v["spare"] if c["name"]}


def rows(companies: dict, skip: set[str]) -> list[dict]:
    found, rates = {}, {}
    for c in companies.values():
        f, pair = c.figures, (c.price_currency, c.currency)
        if c.company_id in skip or c.company_id in found or f.revenue <= 0 or f.ebitda < 0.02 * f.revenue:
            continue
        if pair not in rates:
            rates[pair] = get_rate(*pair)
        claims = (c.total_debt or 0) - (c.cash or 0) + (c.minority_interest or 0)
        ev = c.market_cap * rates[pair] + claims
        if not 1 < ev / f.ebitda < 150:
            continue
        past = f.revenue / f.revenue_prior - 1 if f.revenue_prior else None
        found[c.company_id] = {
            "ticker": c.ticker, "industry": c.industry, "country": c.listing_country, "y": math.log(ev / f.ebitda),
            "claims": claims, "ebitda": f.ebitda, "cap": c.market_cap * rates[pair],
            "net": f.net_income if has_profit(f.net_income, f.revenue) else None,
            "x": features(
                c.expected_growth, past, f.ebitda / f.revenue, f.da / f.ebitda,
                f.capex / f.da if f.capex is not None and f.da else 1.0, claims / f.ebitda,
                (f.net_income or 0) / f.ebitda, c.listing_country,
            ),
        }  # fmt: skip
    return list(found.values())


def fit(data: list[dict]) -> LearnedModel:
    average = mean(r["y"] for r in data)
    countries, industries = {}, {}
    for name in {r["country"] for r in data}:
        ys = [r["y"] for r in data if r["country"] == name]
        countries[name] = (sum(ys) + SHRINK * average) / (len(ys) + SHRINK)
    for r in data:
        for key in (r["industry"], f"{r['country']}|{r['industry']}"):
            total, count = industries.get(key, (0.0, 0))
            industries[key] = (total + r["y"], count + 1)
    model = LearnedModel(
        fitted=date.today(), companies=len(data), average=average, countries=countries, industries=industries,
        shrink=SHRINK, weights=[], means=[], spreads=[], half_range=0,
    )  # fmt: skip

    def level_without(r: dict) -> float:
        """A company must not see its own price in its industry's average."""
        others = dict(industries)
        for key in (r["industry"], f"{r['country']}|{r['industry']}"):
            total, count = industries[key]
            others[key] = (total - r["y"], count - 1)
        return industry_level(model.model_copy(update={"industries": others}), r["industry"], r["country"])

    x = np.array([[*r["x"], level_without(r)] for r in data])
    y = np.array([r["y"] for r in data])
    means, spreads = x.mean(0), x.std(0) + 1e-9
    z = (x - means) / spreads
    weights = np.linalg.solve(z.T @ z + RIDGE * np.eye(z.shape[1]), z.T @ (y - average))
    return model.model_copy(update={"weights": weights.tolist(), "means": means.tolist(), "spreads": spreads.tolist()})


def by_shares(data: list[dict]) -> list[dict]:
    return [{**r, "y": math.log(r["cap"] / r["ebitda"])} for r in data]


def by_profit(data: list[dict]) -> list[dict]:
    rows = [{**r, "y": math.log(r["cap"] / r["net"])} for r in data if r["net"]]
    return [r for r in rows if math.log(2) < r["y"] < math.log(200)]


def fit_all(data: list[dict]) -> LearnedModel:
    return fit(data).model_copy(update={"shares": fit(by_shares(data)), "profit": fit(by_profit(data))})


def price(model: LearnedModel, r: dict) -> float | None:
    """The value of the shares, averaged the same way as engine/learned.py does."""

    def multiple(part: LearnedModel) -> float:
        return math.exp(predict(part, r["x"], industry_level(part, r["industry"], r["country"])))

    answers = [multiple(model) * r["ebitda"] - r["claims"], multiple(model.shares) * r["ebitda"]]
    if r["net"]:
        answers.append(multiple(model.profit) * r["net"])
    good = [a for a in answers if a > 0]
    return math.exp(mean(map(math.log, good))) if good else None


def out_of_fold(data: list[dict]) -> dict[str, float | None]:
    """The value of each company's shares, from a model that never saw it."""
    order, result = random.Random(1).sample(data, len(data)), {}
    for k in range(FOLDS):
        model = fit_all([r for i, r in enumerate(order) if i % FOLDS != k])
        for r in order[k::FOLDS]:
            result[r["ticker"]] = price(model, r)
    return result


def main() -> None:
    data = rows(pickle.loads(STORE.read_bytes()), kept_ids())
    guesses = out_of_fold(data)
    misses = [abs(math.log(guesses[r["ticker"]] / r["cap"])) for r in data if guesses[r["ticker"]]]
    print(f"{len(data)} companies. Value of the shares, unseen ones: middle miss {median(misses):.2f}, average {mean(misses):.2f}")
    model = fit_all(data).model_copy(update={"half_range": median(misses)})
    (CONFIG_DIR / "pricing_model.json").write_text(model.model_dump_json(indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
