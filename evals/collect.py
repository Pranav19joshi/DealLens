"""Downloads the companies the pricing model learns from: python -m evals.collect

The data stays on this computer. Companies kept for fair tests are never downloaded here.
"""

import json
import pickle
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from deallens.data.errors import MarketDataError
from deallens.data.market import YahooSource
from evals.pick import FOLDER, MARKETS, SECTORS, SEED, listed

STORE = Path(__file__).parent.parent / "runs" / "learning_companies.pkl"  # runs/ is not in Git
PER_COUNTRY, THREADS = 700, 4


def kept_for_tests() -> set[str]:
    names = set()
    for file in FOLDER.glob("companies_*.json"):
        for lists in json.loads(file.read_text(encoding="utf-8")).values():
            names |= {c["ticker"] for c in lists["test"] + lists["spare"]}
    return names


def main(minutes: float) -> None:
    stop, source = time.time() + 60 * minutes, YahooSource()
    have = pickle.loads(STORE.read_bytes()) if STORE.exists() else {}
    skip, rng, todo = kept_for_tests() | set(have), random.Random(SEED), []
    for region, smallest, exchanges in MARKETS.values():
        found = [q["symbol"] for s in SECTORS for q in listed(region, s, smallest, exchanges)]
        rng.shuffle(found)
        todo.append([t for t in found if t not in skip][:PER_COUNTRY])
    # Alternate between the countries, so stopping early keeps them balanced.
    order = [t for pair in zip(*todo) for t in pair]

    def get(ticker: str) -> None:
        if time.time() > stop:
            return
        try:
            have[ticker] = source.fetch(ticker)
        except MarketDataError:
            pass

    with ThreadPoolExecutor(THREADS) as pool:
        for i, _ in enumerate(pool.map(get, order)):
            if i % 50 == 0:
                STORE.write_bytes(pickle.dumps(dict(have)))
                print(i, len(have), flush=True)
    STORE.write_bytes(pickle.dumps(have))
    print("companies:", len(have))


if __name__ == "__main__":
    main(float(sys.argv[1]) if len(sys.argv) > 1 else 60)
