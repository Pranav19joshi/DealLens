"""Draws the test companies at random, so nobody can pick easy ones: python -m evals.pick

They were drawn once, before the last changes to the valuation, and are used only for the final score.
"""

import json
import pickle
import random
from pathlib import Path

import yfinance as yf
from yfinance import EquityQuery as Q

FOLDER = Path(__file__).parent
ROUND = 4  # raise this for every new fair test; a company is never drawn twice
FILE = FOLDER / f"companies_{ROUND}.json"
SEED = 20261226 + ROUND
SECTORS = [
    "Basic Materials", "Communication Services", "Consumer Cyclical", "Consumer Defensive", "Energy",
    "Healthcare", "Industrials", "Technology", "Utilities",
]  # fmt: skip
# Region, smallest market value and the home exchanges.
MARKETS = {"IN": ("in", 2e10, {"NSI"}), "US": ("us", 1e9, {"NMS", "NYQ", "NGM", "NCM"})}
COUNT, SPARE = 15, 5  # per country; a spare replaces a company that can't be valued


def listed(region: str, sector: str, smallest: float, exchanges: set[str]) -> list[dict]:
    query = Q("and", [Q("eq", ["region", region]), Q("eq", ["sector", sector]), Q("gt", ["intradaymarketcap", smallest])])
    found, offset = [], 0
    while True:
        page = yf.screen(query, size=250, offset=offset, sortField="intradaymarketcap", sortAsc=False)
        found += page["quotes"]
        offset += 250
        if offset >= page["total"] or not page["quotes"]:
            return [q for q in found if q.get("exchange") in exchanges and q.get("quoteType") == "EQUITY" and "-P" not in q["symbol"]]


def main(used: set[str]) -> None:
    rng, result = random.Random(SEED), {}
    for country, (region, smallest, exchanges) in MARKETS.items():
        pools = {s: listed(region, s, smallest, exchanges) for s in SECTORS}
        order = rng.sample(SECTORS, len(SECTORS))
        chosen: list[dict] = []
        while len(chosen) < COUNT + SPARE:
            sector = order[len(chosen) % len(order)]
            q = rng.choice(sorted(pools[sector], key=lambda q: q["symbol"]))
            if q["symbol"] not in used and q["symbol"] not in {c["ticker"] for c in chosen}:
                chosen.append({"ticker": q["symbol"], "name": q.get("longName") or q.get("shortName"), "sector": sector})
        result[country] = {"test": chosen[:COUNT], "spare": chosen[COUNT:], "drawn_from": sum(map(len, pools.values()))}
    FILE.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    if FILE.exists():
        raise SystemExit(f"{FILE.name} already exists. The companies are drawn only once.")
    seen = set((FOLDER / "used_before.txt").read_text(encoding="utf-8").split())
    for earlier in FOLDER.glob("companies_*.json"):
        for lists in json.loads(earlier.read_text(encoding="utf-8")).values():
            seen |= {c["ticker"] for c in lists["test"] + lists["spare"]}
    # The pricing model has already seen the prices of these.
    learned = FOLDER.parent / "runs" / "learning_companies.pkl"
    if learned.exists():
        seen |= set(pickle.loads(learned.read_bytes()))
    main(seen)
