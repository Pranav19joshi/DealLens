"""Stage 3b: Python computes the ratio flags, the LLM finds written ones in the news."""

import asyncio
import json
from collections.abc import Callable

from deallens.data.errors import MarketDataError
from deallens.data.news import NewsItem
from deallens.engine.risk_tier import ratio_flags, risk_tier
from deallens.engine.text_checks import numbers_in, quote_ok, stray_numbers
from deallens.llm.base import LLMProvider, ask, load_prompt
from deallens.schemas import Financials, QualFlag, RiskIdea, RiskIdeas, Risks, RiskSettings

GetNews = Callable[[str, str], list[NewsItem]]
MAX_PROTECTIONS = 3


def shorten(text: str, limit: int) -> str:
    """Cuts at a space, so a quote can't end partway through a word or number."""
    return text if len(text) <= limit else text[: limit + 1].rsplit(" ", 1)[0]


def check_flag(idea: RiskIdea, texts: dict[str, str], items: dict[str, NewsItem]) -> QualFlag:
    text, item = texts.get(idea.source_id, ""), items.get(idea.source_id)
    # A number in the summary must be in the story too.
    verified = quote_ok(idea.quote, text) and numbers_in(idea.summary) <= numbers_in(text)
    return QualFlag(
        category=idea.category,
        severity=idea.severity,
        summary=idea.summary,
        quote=idea.quote,
        source=f"{item.publisher}, {item.date}, {item.url}" if item else "Unknown source",
        verified=verified,
    )


async def find_risks(
    fin: Financials, ticker: str, provider: LLMProvider, get_news: GetNews, settings: RiskSettings
) -> Risks:
    quant, notes = ratio_flags(fin, settings)
    qual: list[QualFlag] = []
    protections: list[str] = []

    try:
        news = (await asyncio.to_thread(get_news, ticker, fin.company_name))[: settings.max_news]
    except MarketDataError as e:
        news = []
        notes.append(f"Written risks not checked: {e}")
    else:
        if not news:
            notes.append("Written risks not checked: no recent news about the company was found")

    # No news means nothing to read, so no LLM call.
    if news:
        items = {f"N{i}": item for i, item in enumerate(news, start=1)}
        texts = {key: shorten(item.text, settings.max_news_chars) for key, item in items.items()}
        sent = [{"id": key, "date": items[key].date, "text": text} for key, text in texts.items()]
        payload = json.dumps({"company": fin.company_name, "news": sent}, ensure_ascii=False)
        answer = await ask(provider, load_prompt("risk"), payload, RiskIdeas)
        qual = [check_flag(idea, texts, items) for idea in answer.flags]
        # A deal term is only as good as the risk behind it.
        for idea, flag in zip(answer.flags, qual, strict=True):
            term = idea.protection.strip()
            term = term[:1].upper() + term[1:]
            if term and flag.verified and term not in protections and not stray_numbers(term, [fin.company_name]):
                protections.append(term)
        notes.append(f"Written risks come from {len(news)} news headlines and summaries, not company filings")

    return Risks(
        risk_tier=risk_tier(quant, qual),
        quant_flags=quant,
        qual_flags=qual,
        protections=protections[:MAX_PROTECTIONS],
        news_count=len(news),
        notes=notes,
    )
