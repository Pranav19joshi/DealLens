"""The fair test, on companies nothing was tuned on.

1. python -m evals.run gather    finds similar companies with the LLM and saves the inputs, without any values
2. python -m evals.run           values them once with the current rules, then shows the results
   python -m evals.run --report  only shows the newest results

Finish every change to the valuation before step 2: the first score counts.
"""

import asyncio
import json
import math
import pickle
import sys
from hashlib import sha256
from math import exp
from pathlib import Path
from statistics import median

from dotenv import load_dotenv

from deallens.config import load_assumptions, load_market
from deallens.data.errors import MarketDataError
from deallens.data.fx import get_rate
from deallens.data.market import YahooSource
from deallens.engine.learned import industry_level
from deallens.engine.validate import validate
from deallens.engine.valuation import value_company
from deallens.llm.base import LLMError
from deallens.llm.providers import make_provider
from deallens.schemas import Overrides
from deallens.stages.extract import financials_from_market, unit_for
from deallens.stages.peers import find_peers
from evals.collect import STORE
from evals.pick import FILE, MARKETS, ROUND

FOLDER = Path(__file__).parent
ROOT = FOLDER.parent
RESULTS = FOLDER / f"results_{ROUND}.json"
INPUTS = ROOT / "runs" / f"test_inputs_{ROUND}.pkl"  # Yahoo's data stays on this computer
AT_ONCE, BUSY_WAIT = 2, 60
CLOSE = 0.25


def fingerprint() -> str:
    """Changes when the valuation code or settings do."""
    files = [*ROOT.glob("deallens/engine/*.py"), *ROOT.glob("config/*")]
    return sha256(b"".join(f.read_bytes().replace(b"\r\n", b"\n") for f in sorted(files))).hexdigest()[:12]


class Busy(Exception):
    """Yahoo refuses more requests for a while."""


async def inputs(ticker: str, country: str, source, provider) -> dict:
    company = await asyncio.to_thread(source.fetch, ticker)
    now = load_assumptions()
    if company.currency not in now.dcf.terminal_growth:
        raise MarketDataError(f"reports in {company.currency}")
    fin, size = financials_from_market(company), unit_for(company.currency)[1]
    checks = validate(fin, now.validation)  # DealLens turns these companies away too
    if not checks.ok:
        raise MarketDataError("; ".join(checks.errors))
    cap = company.market_cap * get_rate(company.price_currency, company.currency) / size
    peers = await find_peers(fin, fin.revenue * size, provider, source, get_rate, now)
    # A peer missing because Yahoo refused to answer would make the test unfair.
    if any("RateLimit" in e.reason for e in peers.excluded):
        raise Busy(ticker)
    return {"ticker": ticker, "country": country, "fin": fin, "peers": peers, "market": cap}


async def gather() -> None:
    saved = pickle.loads(INPUTS.read_bytes()) if INPUTS.exists() else {"companies": {}, "left_out": {}}
    source, provider = YahooSource(), make_provider()
    if STORE.exists():  # companies already downloaded for the pricing model
        source._companies.update(pickle.loads(STORE.read_bytes()))
    limit = asyncio.Semaphore(AT_ONCE)

    async def one(ticker: str, country: str) -> None:
        async with limit:
            try:
                saved["companies"][ticker] = await inputs(ticker, country, source, provider)
            except Busy:
                print(ticker, "Yahoo is busy, trying again later", flush=True)
                await asyncio.sleep(BUSY_WAIT)
                return
            except MarketDataError as e:
                if "RateLimit" in str(e):
                    await asyncio.sleep(BUSY_WAIT)
                    return
                saved["left_out"][ticker] = str(e)
        INPUTS.write_bytes(pickle.dumps(saved))
        print(ticker, saved["left_out"].get(ticker, "ready"), flush=True)

    for country, lists in json.loads(FILE.read_text(encoding="utf-8")).items():
        picks = [c["ticker"] for c in lists["test"] + lists["spare"]]
        while True:  # a spare takes the place of a company that can't be valued
            wanted = [t for t in picks if t not in saved["left_out"]][: len(lists["test"])]
            missing = [t for t in wanted if t not in saved["companies"]]
            if not missing:
                break
            try:
                await asyncio.gather(*(one(t, country) for t in missing))
            except LLMError as e:
                raise SystemExit(f"Stopped: {e}\nRun this again later to carry on.") from e
    print("All inputs are ready. Tokens:", provider.tokens)


def score_all() -> None:
    if RESULTS.exists():
        raise SystemExit(f"{RESULTS.name} already exists. The first score counts.")
    saved, now, before = pickle.loads(INPUTS.read_bytes()), load_assumptions(), load_assumptions()
    before.blend.learned_weight = 0  # change this to undo whatever the round is testing
    companies = {}
    for ticker, r in saved["companies"].items():
        fin, peers, market = r["fin"], r["peers"], load_market(r["fin"].currency)

        def score(assumptions) -> dict:
            v = value_company(fin, peers, assumptions, market, Overrides())
            parts = {"comps": v.comps and v.comps.equity, "dcf": v.dcf and v.dcf.equity, "learned": v.ml_model, "blended": v.blended}
            return {
                **{k: part.mid if part else None for k, part in parts.items()},
                "low": v.blended.low if v.blended else None, "high": v.blended.high if v.blended else None,
                "peers": [p.ticker for p in peers.selected], "confidence": v.confidence.value,
            }  # fmt: skip

        claims = (fin.total_debt or 0) - (fin.cash or 0) + (fin.minority_interest or 0)
        usual = exp(industry_level(now.learned, fin.industry, fin.country))
        companies[ticker] = {
            "ticker": ticker, "name": fin.company_name, "country": r["country"], "industry": fin.industry, "market": r["market"],
            "now": score(now), "before": score(before),
            "industry_multiple": usual * fin.ebitda - claims if (fin.ebitda or 0) > 0 else None,
            "hard": (fin.ebitda or 0) < 0.10 * fin.revenue or claims > 0.20 * (r["market"] + claims),
        }  # fmt: skip
    done = {"version": fingerprint(), "companies": companies, "left_out": saved["left_out"]}
    RESULTS.write_text(json.dumps(done, indent=1, ensure_ascii=False), encoding="utf-8")


def miss(estimate: float | None, market: float) -> float | None:
    """How far off, as a multiple: 0.69 is twice or half the market value. Capped at 3 (20 times)."""
    if estimate is None:
        return None
    return min(3.0, abs(math.log(estimate / market))) if estimate > 0 else 3.0


def report() -> None:
    finished = RESULTS if RESULTS.exists() else max(FOLDER.glob("results_[0-9].json"))
    print(f"Results from {finished.name}")
    rows = list(json.loads(finished.read_text(encoding="utf-8"))["companies"].values())
    ways = {
        "DealLens now": lambda r: r["now"]["blended"],
        "DealLens before": lambda r: r["before"]["blended"],
        "Only similar companies": lambda r: r["now"]["comps"],
        "Only DCF": lambda r: r["now"]["dcf"],
        "Only learned prices": lambda r: r["now"].get("learned"),
        "Industry's usual multiple": lambda r: r["industry_multiple"],
    }

    def line(name, group, way):
        pairs = [(way(r), r["market"]) for r in group]
        errors = [e for v, m in pairs if (e := miss(v, m)) is not None]
        off = [abs(v / m - 1) for v, m in pairs if v is not None]
        if errors:
            print(f"{name:30} n={len(errors):<3} middle miss {median(errors):.2f}  average {sum(errors) / len(errors):.2f}  middle % off {median(off):4.0%}  within 25% {sum(o <= CLOSE for o in off)}/{len(off)}")

    for country in (None, *MARKETS):
        group = [r for r in rows if country in (None, r["country"])]
        print(f"\n{country or 'All'}: {len(group)} companies")
        for name, way in ways.items():
            line(name, group, way)
    print("\nBy confidence")
    for level in ("High", "Medium", "Low"):
        line(level, [r for r in rows if r["now"]["confidence"] == level], ways["DealLens now"])
    hard = [r for r in rows if r.get("hard")]
    print(f"\nHeavy debt or thin profit: {len(hard)} companies")
    for name in ("DealLens now", "DealLens before"):
        line(name, hard, ways[name])
    both = [r for r in rows if r["now"]["blended"] is not None and r["before"]["blended"] is not None]
    print(f"\nOnly the {len(both)} companies valued both ways")
    for name in ("DealLens now", "DealLens before", "Industry's usual multiple"):
        line(name, both, ways[name])
    print("\nCan't be valued:", ", ".join(r["ticker"] for r in rows if r["now"]["blended"] is None) or "none")


if __name__ == "__main__":
    load_dotenv()
    if "gather" in sys.argv:
        asyncio.run(gather())
    else:
        if "--report" not in sys.argv:
            score_all()
        report()
