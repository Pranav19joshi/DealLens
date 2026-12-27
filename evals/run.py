"""Values the locked test companies and compares them with the market: python -m evals.run

Each company is saved as soon as it is done, so a stopped run carries on where it was. Nothing is
valued twice: the first result counts. Only the peers step uses the LLM (about 1,500 tokens each).
"""

import asyncio
import json
import math
import random
import re
import sys
from hashlib import sha256
from pathlib import Path
from statistics import median

import yfinance as yf
from dotenv import load_dotenv
from yfinance import EquityQuery as Q

from deallens.config import load_assumptions, load_market
from deallens.data.errors import MarketDataError
from deallens.data.fx import get_rate
from deallens.data.market import YahooSource, company_id
from deallens.engine.peer_filter import filter_peers
from deallens.engine.valuation import value_company
from deallens.llm.base import LLMError
from deallens.llm.providers import make_provider
from deallens.schemas import PeerIdea
from deallens.stages.extract import financials_from_market, unit_for
from deallens.stages.peers import build_candidate, find_peers
from evals.pick import MARKETS, SEED

FOLDER = Path(__file__).parent
RESULTS = FOLDER / "results.json"
ROOT = FOLDER.parent
RANDOM_PEERS, HIDDEN_PER_COUNTRY = 8, 5
CLOSE = 0.25


def fingerprint() -> str:
    """Changes when the valuation code, settings or prompts do."""
    files = [*ROOT.glob("deallens/engine/*.py"), *ROOT.glob("config/*.yaml"), ROOT / "prompts/peers.md"]
    return sha256(b"".join(f.read_bytes().replace(b"\r\n", b"\n") for f in sorted(files))).hexdigest()[:12]


def before():
    """The settings used before this test was made."""
    a = load_assumptions()
    a.comps.growth_effect, a.dcf.mid_year, a.blend.comps_weight, a.doubts = 0, False, 0.60, None
    return a


def hide_name(fin, ticker: str):
    """The same company without its name. Product names in the description can still give it away."""
    words = [w for w in re.findall(r"\w+", fin.company_name) if len(w) > 2 and w.lower() not in {"limited", "inc", "corp", "corporation", "company", "ltd", "the", "and", "group", "holdings"}]
    words += [ticker.partition(".")[0], "".join(w[0] for w in re.findall(r"\w+", fin.company_name)[:3])]
    text = fin.business_summary
    for w in words:
        text = re.sub(rf"\b{re.escape(w)}\b", "[hidden]", text, flags=re.IGNORECASE)
    return fin.model_copy(update={"company_name": "[hidden]", "business_summary": text})


def random_peers(company, country: str, source) -> list:
    """Random companies from the same industry and country, picked without the LLM."""
    region, smallest, exchanges = MARKETS[country]
    # The screener spells some names differently, such as "Utilities\u2014Regulated Electric".
    plain = lambda name: re.sub(r"\W+", "", name)
    known = set().union(*Q("eq", ["region", region]).valid_values["industry"].values())
    industry = next((n for n in known if plain(n) == plain(company.industry)), None)
    if industry is None:
        return []
    query = Q("and", [Q("eq", ["region", region]), Q("eq", ["industry", industry]), Q("gt", ["intradaymarketcap", smallest])])
    quotes = yf.screen(query, size=250, sortField="intradaymarketcap", sortAsc=False)["quotes"]
    symbols = sorted(q["symbol"] for q in quotes if q.get("exchange") in exchanges)
    random.Random(SEED).shuffle(symbols)
    found = []
    for symbol in symbols:
        if len(found) == RANDOM_PEERS:
            break
        try:
            peer = source.fetch(symbol)
        except MarketDataError:
            continue
        if peer.company_id != company.company_id:
            found.append(peer)
    return found


async def value(ticker: str, country: str, hidden: bool, source, provider) -> dict:
    if re.search(r"-P[A-Z]?$", ticker):
        raise MarketDataError("a preferred share, so its price isn't the company's value")
    company = await asyncio.to_thread(source.fetch, ticker)
    now, old = load_assumptions(), before()
    if company.currency not in now.dcf.terminal_growth:
        raise MarketDataError(f"reports in {company.currency}")
    fin, size = financials_from_market(company), unit_for(company.currency)[1]
    market, revenue = load_market(company.currency), fin.revenue * size
    cap = company.market_cap * get_rate(company.price_currency, company.currency) / size

    def score(peers, assumptions) -> dict:
        v = value_company(fin, peers, assumptions, market)
        out = {"peers": [p.ticker for p in peers.selected], "confidence": v.confidence.value}
        for name in ("comps", "dcf", "blended"):
            part = getattr(v, name)
            part = part if name == "blended" or part is None else part.equity
            out[name] = None if part is None else part.mid
        return out

    used = provider.tokens
    result = {"ticker": ticker, "name": company.name, "country": country, "industry": company.industry, "market": cap, "flags": fin.flags}
    peers = await find_peers(fin, revenue, provider, source, get_rate, now)
    result["now"], result["before"] = score(peers, now), score(peers, old)
    others = await asyncio.to_thread(random_peers, company, country, source)
    candidates = [build_candidate(PeerIdea(ticker=c.company_id, name=c.name, why_similar=""), c, fin.currency, revenue, get_rate) for c in others]
    result["random"] = score(filter_peers(fin, candidates, now), now)
    multiples = [c.peer.ev_ebitda for c in candidates if c.peer.ev_ebitda]
    claims = (fin.total_debt or 0) - (fin.cash or 0) + (fin.minority_interest or 0)
    result["industry_multiple"] = median(multiples) * fin.ebitda - claims if multiples and (fin.ebitda or 0) > 0 else None
    if hidden:
        blind = await find_peers(hide_name(fin, ticker), revenue, provider, source, get_rate, now)
        blind.selected = [p for p in blind.selected if company_id(p.name) != company.company_id]
        result["name_hidden"] = score(blind, now)
    result["tokens"] = provider.tokens - used
    return result


def load() -> dict:
    return json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.exists() else {"version": fingerprint(), "companies": {}, "left_out": {}}


async def main() -> None:
    done, picks = load(), json.loads((FOLDER / "companies.json").read_text(encoding="utf-8"))
    if done["version"] != fingerprint():
        raise SystemExit("The valuation changed after this test began. Mixing the two would make the score meaningless.")
    source, provider = YahooSource(), make_provider()
    for country, lists in picks.items():
        good = 0
        for i, pick in enumerate(lists["test"] + lists["spare"]):
            ticker = pick["ticker"]
            if good == len(lists["test"]):
                break
            if ticker in done["left_out"]:
                continue
            if ticker not in done["companies"]:
                try:
                    done["companies"][ticker] = await value(ticker, country, i < HIDDEN_PER_COUNTRY, source, provider)
                except MarketDataError as e:
                    done["left_out"][ticker] = str(e)
                except LLMError as e:
                    raise SystemExit(f"Stopped at {ticker}: {e}\nRun this again later to carry on.") from e
                RESULTS.write_text(json.dumps(done, indent=1, ensure_ascii=False), encoding="utf-8")
                print(ticker, done["left_out"].get(ticker) or f"done, {done['companies'][ticker]['tokens']} tokens", flush=True)
            good += ticker in done["companies"]
    report()


def miss(estimate: float | None, market: float) -> float | None:
    """How far off, as a multiple: 0.69 is twice or half the market value. Capped at 3 (20 times)."""
    if estimate is None:
        return None
    return min(3.0, abs(math.log(estimate / market))) if estimate > 0 else 3.0


def report() -> None:
    rows = list(load()["companies"].values())
    ways = {
        "DealLens now": lambda r: r["now"]["blended"],
        "DealLens before": lambda r: r["before"]["blended"],
        "Only similar companies": lambda r: r["now"]["comps"],
        "Only DCF": lambda r: r["now"]["dcf"],
        "Random peers, same industry": lambda r: r["random"]["blended"],
        "Industry's middle multiple": lambda r: r["industry_multiple"],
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
    print("\nThe same companies with the name shown and hidden")
    both = [r for r in rows if "name_hidden" in r]
    line("Name shown", both, ways["DealLens now"])
    line("Name hidden", both, lambda r: r["name_hidden"]["blended"])


if __name__ == "__main__":
    report() if "--report" in sys.argv else (load_dotenv(), asyncio.run(main()))
