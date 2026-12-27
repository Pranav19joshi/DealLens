"""Stage 3a: the LLM suggests tickers, Python fetches and filters them."""

import asyncio
import json
from collections.abc import Callable
from typing import Protocol

from deallens.data.errors import MarketDataError
from deallens.data.market import CompanyData, UnsupportedCompany, company_id, same_company
from deallens.engine.peer_filter import filter_peers
from deallens.llm.base import AnswerError, LLMProvider, ask, load_prompt
from deallens.schemas import Assumptions, Financials, Peer, PeerCandidate, PeerIdea, PeerIdeas, PeerJudgements, PeerSet

MAX_IDEAS = 20
PARALLEL_FETCHES = 4
DESCRIPTION_CHARS = 400

GetRate = Callable[[str, str], float]


class MarketSource(Protocol):
    def fetch(self, ticker: str) -> CompanyData: ...
    def find_ticker(self, name: str, like: str) -> str | None: ...


def describe_target(fin: Financials) -> str:
    """What the LLM sees. No price or market cap."""
    growth = fin.revenue / fin.revenue_prior - 1 if (fin.revenue_prior or 0) > 0 else None
    return json.dumps(
        {
            "company_name": fin.company_name,
            "business_summary": fin.business_summary,
            "country": fin.country,
            "revenue": f"{fin.revenue:,.0f} {fin.currency} {fin.unit_scale}",
            "revenue_growth": None if growth is None else f"{growth:.1%}",
            "ebitda_margin": None if fin.ebitda is None else f"{fin.ebitda / fin.revenue:.1%}",
        },
        ensure_ascii=False,
        indent=2,
    )


def build_candidate(
    idea: PeerIdea, company: CompanyData, target_currency: str, target_revenue: float, get_rate: GetRate
) -> PeerCandidate:
    """target_revenue is in whole units of target_currency."""
    f = company.figures
    # Market cap goes into the reporting currency, so both halves of the multiple match.
    fx = get_rate(company.price_currency, company.currency)
    market_cap = company.market_cap * fx
    ev = market_cap + (company.total_debt or 0) - (company.cash or 0) + (company.minority_interest or 0) - (company.stakes or 0)
    flags = list(f.flags)
    if company.total_debt is None:
        flags.append("Debt is missing; treated as zero")
    relative = f.revenue * get_rate(company.currency, target_currency) / target_revenue
    peer = Peer(
        ticker=idea.ticker,
        name=company.name,
        ev_ebitda=ev / f.ebitda if f.ebitda > 0 else None,
        ev_revenue=ev / f.revenue if f.revenue > 0 else None,
        growth=f.revenue / f.revenue_prior - 1 if f.revenue_prior else None,
        expected_growth=company.expected_growth,
        ebitda_margin=f.ebitda / f.revenue if f.revenue > 0 else None,
        beta=company.beta,
        debt_to_equity=None if company.total_debt is None else company.total_debt / market_cap,
        listing_country=company.listing_country,
        period_type=f.period_type,
        why_similar=idea.why_similar,
        business=idea.business,
        industry=company.industry,
        fx_rate=fx,
        flags=flags,
    )
    return PeerCandidate(
        peer=peer,
        company_id=company.company_id,
        home_country=company.home_country,
        revenue_vs_target=relative if relative > 0 else None,
        description=f"{company.industry}. {company.summary[:DESCRIPTION_CHARS]}",
    )


def failed_candidate(idea: PeerIdea, error: MarketDataError) -> PeerCandidate:
    return PeerCandidate(
        peer=Peer(ticker=idea.ticker, name=idea.ticker, listing_country="", period_type="FY"),
        company_id=idea.ticker,
        home_country="",
        is_bank_or_insurer=isinstance(error, UnsupportedCompany),
        fetch_error=None if isinstance(error, UnsupportedCompany) else str(error),
    )


def fetch_peer(idea: PeerIdea, source: MarketSource) -> tuple[PeerIdea, CompanyData]:
    """The LLM can get a ticker wrong, so the company's name must match too."""
    try:
        company = source.fetch(idea.ticker)
        if same_company(idea.name, company.name):
            return idea, company
        error = MarketDataError(f"this ticker belongs to {company.name}, not {idea.name}")
    except UnsupportedCompany:
        raise
    except MarketDataError as e:
        error = e
    ticker = source.find_ticker(idea.name, idea.ticker)
    if ticker is None or ticker == idea.ticker:
        raise error
    return idea.model_copy(update={"ticker": ticker}), source.fetch(ticker)


async def check_businesses(fin: Financials, candidates: list[PeerCandidate], provider: LLMProvider) -> None:
    """The first answer comes from the LLM's memory. This one is based on what each company really does."""
    known = {f"C{i}": c for i, c in enumerate(candidates, start=1) if not c.fetch_error and not c.is_bank_or_insurer}
    if not known:
        return
    text = json.dumps(
        {
            "target": {"name": fin.company_name, "description": fin.business_summary[: 2 * DESCRIPTION_CHARS]},
            "companies": [{"id": i, "name": c.peer.name, "description": c.description} for i, c in known.items()],
        },
        ensure_ascii=False,
    )

    def complete(answer: PeerJudgements) -> None:
        if missing := set(known) - {j.id for j in answer.companies}:
            raise AnswerError(f"These ids are missing: {', '.join(sorted(missing))}")

    answer = await ask(provider, load_prompt("peers_check"), text, PeerJudgements, complete)
    for j in answer.companies:
        if (c := known.get(j.id)) is None:
            continue
        if j.business == "unrelated":
            c.unrelated = j.why
        else:
            c.peer.business, c.peer.why_similar = j.business, j.why


async def find_peers(
    fin: Financials,
    target_revenue: float,
    provider: LLMProvider,
    source: MarketSource,
    get_rate: GetRate,
    assumptions: Assumptions,
) -> PeerSet:
    ideas = await ask(provider, load_prompt("peers"), describe_target(fin), PeerIdeas)
    unique = {idea.ticker.strip().upper(): idea for idea in reversed(ideas.peers)}
    ordered = [i.model_copy(update={"ticker": t}) for t, i in reversed(unique.items())][:MAX_IDEAS]
    limit = asyncio.Semaphore(PARALLEL_FETCHES)

    def load(idea: PeerIdea) -> PeerCandidate:
        try:
            found, company = fetch_peer(idea, source)
            candidate = build_candidate(found, company, fin.currency, target_revenue, get_rate)
            if found.ticker != idea.ticker:
                candidate.peer.flags.append(f"The LLM suggested {idea.ticker}; found by name instead")
            return candidate
        except MarketDataError as e:
            return failed_candidate(idea, e)

    async def load_limited(idea: PeerIdea) -> PeerCandidate:
        async with limit:
            return await asyncio.to_thread(load, idea)

    candidates = await asyncio.gather(*(load_limited(i) for i in ordered))
    # The target can come back under another listing, so compare companies, not tickers.
    target = company_id(fin.company_name)
    others = [c for c in candidates if c.company_id != target]
    await check_businesses(fin, others, provider)
    return filter_peers(fin, others, assumptions)
