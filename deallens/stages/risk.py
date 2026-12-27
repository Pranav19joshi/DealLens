"""Stage 3b: Python computes the ratio flags, the LLM finds written ones in the news, a filing or the PDF."""

import asyncio
import json
from collections.abc import Callable

from deallens.data.errors import MarketDataError
from deallens.data.filings import Filing
from deallens.data.news import NewsItem
from deallens.data.pdf import risk_passages
from deallens.engine.risk_tier import ratio_flags, risk_tier
from deallens.engine.text_checks import numbers_in, quote_ok, stray_numbers
from deallens.llm.base import LLMProvider, ask, load_prompt
from deallens.schemas import Financials, QualFlag, RiskIdea, RiskIdeas, Risks, RiskSettings

GetNews = Callable[[str, str], list[NewsItem]]
GetFiling = Callable[[str], Filing | None]
MAX_PROTECTIONS = 3


def shorten(text: str, limit: int) -> str:
    """Cuts at a space, so a quote can't end partway through a word or number."""
    return text if len(text) <= limit else text[: limit + 1].rsplit(" ", 1)[0]


def check_flag(idea: RiskIdea, texts: dict[str, str], sources: dict[str, str]) -> QualFlag:
    text = texts.get(idea.source_id, "")
    # Models like to end a quote with a full stop that isn't there.
    quote = idea.quote.strip().rstrip(".,;: ")
    # A number in the summary must be in the text too.
    verified = quote_ok(quote, text) and numbers_in(idea.summary) <= numbers_in(text)
    return QualFlag(
        category=idea.category,
        severity=idea.severity,
        summary=idea.summary,
        quote=quote,
        source=sources.get(idea.source_id, "Unknown source"),
        verified=verified,
    )


def check_answer(answer: RiskIdeas, texts: dict[str, str], sources: dict[str, str], company: str) -> tuple[list[QualFlag], list[str]]:
    # One quote is one problem, even if the LLM describes it twice. The first counts.
    ideas = list({idea.quote.strip().rstrip(".,;: "): idea for idea in reversed(answer.flags)}.values())[::-1]
    flags = [check_flag(idea, texts, sources) for idea in ideas]
    protections: list[str] = []
    # A deal term is only as good as the risk behind it.
    for idea, flag in zip(ideas, flags, strict=True):
        term = idea.protection.strip()
        term = term[:1].upper() + term[1:]
        if term and flag.verified and term not in protections and not stray_numbers(term, [company]):
            protections.append(term)
    return flags, protections[:MAX_PROTECTIONS]


def pick_passages(pages: list[str], provider: LLMProvider, settings: RiskSettings) -> list[tuple[int, str]]:
    """As much as the provider can take. Every passage that isn't sent is a risk nobody sees."""
    size = settings.max_passage_chars
    count = max(settings.max_passages, provider.risk_chars // size)
    return risk_passages(pages, count, size, 2 if count == settings.max_passages else None)


async def read_passages(
    company: str, pages: list[str], source: str, provider: LLMProvider, settings: RiskSettings, known: list[str] | None = None
) -> tuple[list[QualFlag], list[str], int]:
    """Returns the flags, the deal terms and how many passages were read. source may hold {page}.
    known are problems found elsewhere, so they aren't counted twice."""
    passages = pick_passages(pages, provider, settings)
    if not passages:
        return [], [], 0
    ids = {f"P{i}": passage for i, passage in enumerate(passages, start=1)}
    sources = {key: source.format(page=page) for key, (page, _) in ids.items()}
    sent = [{"id": key, "text": text} for key, (_, text) in ids.items()]
    payload = {"company": company, "passages": sent} | ({"already_found": known} if known else {})
    answer = await ask(provider, load_prompt("risk_document"), json.dumps(payload, ensure_ascii=False), RiskIdeas)
    # Quotes are checked against the whole page, because a sentence can run on into the next passage.
    whole = {key: pages[page - 1] for key, (page, _) in ids.items()}
    return *check_answer(answer, whole, sources, company), len(passages)


async def find_document_risks(fin: Financials, pages: list[str], provider: LLMProvider, settings: RiskSettings) -> Risks:
    """pages must already be free of asking prices."""
    quant, notes = ratio_flags(fin, settings)
    qual, protections, count = await read_passages(fin.company_name, pages, "Company document, page {page}", provider, settings)
    if count:
        notes.append(f"Written risks come from {count} passage{'s' * (count > 1)} of the PDF picked by keywords, not the whole document")
    else:
        notes.append("Written risks not checked: there is no text about risks to read")
    notes.append("Recent news was not checked")
    return Risks(
        risk_tier=risk_tier(quant, qual),
        quant_flags=quant,
        qual_flags=qual,
        protections=protections,
        passage_count=count,
        notes=notes,
    )


async def find_risks(
    fin: Financials,
    ticker: str,
    provider: LLMProvider,
    get_news: GetNews,
    settings: RiskSettings,
    get_filing: GetFiling | None = None,
) -> Risks:
    quant, notes = ratio_flags(fin, settings)
    qual: list[QualFlag] = []
    protections: list[str] = []

    try:
        news = (await asyncio.to_thread(get_news, ticker, fin.company_name))[: settings.max_news]
    except MarketDataError as e:
        news = []
        notes.append(f"News not checked: {e}")
    else:
        if not news:
            notes.append("News not checked: no recent news about the company was found")

    # No news means nothing to read, so no LLM call.
    if news:
        items = {f"N{i}": item for i, item in enumerate(news, start=1)}
        texts = {key: shorten(item.text, settings.max_news_chars) for key, item in items.items()}
        sent = [{"id": key, "date": items[key].date, "text": text} for key, text in texts.items()]
        payload = json.dumps({"company": fin.company_name, "news": sent}, ensure_ascii=False)
        answer = await ask(provider, load_prompt("risk"), payload, RiskIdeas)
        sources = {key: f"{item.publisher}, {item.date}, {item.url}" for key, item in items.items()}
        qual, protections = check_answer(answer, texts, sources, fin.company_name)
        notes.append(f"Written risks come from {len(news)} news headlines and summaries")

    filing, count = None, 0
    if get_filing:
        try:
            filing = await asyncio.to_thread(get_filing, ticker)
        except MarketDataError as e:
            notes.append(f"Company filing not checked: {e}")
        else:
            if filing is None:
                notes.append("No company filing was checked: Yahoo has no recent one for this company")
    if filing:
        known = [f.summary for f in qual if f.verified]
        more, terms, count = await read_passages(fin.company_name, filing.pages, f"{filing.name}, {filing.url}", provider, settings, known)
        qual += more
        protections = list(dict.fromkeys([*protections, *terms]))[:MAX_PROTECTIONS]
        notes.append(f"Written risks also come from {count} passages of the {filing.name}, picked by keywords")

    return Risks(
        risk_tier=risk_tier(quant, qual),
        quant_flags=quant,
        qual_flags=qual,
        protections=protections,
        news_count=len(news),
        passage_count=count,
        filing=filing.name if filing and count else None,
        notes=notes,
    )
