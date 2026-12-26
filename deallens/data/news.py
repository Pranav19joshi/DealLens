"""Recent news about one company, from Yahoo Finance."""

import re
from dataclasses import dataclass

import yfinance as yf

from deallens.data.errors import MarketDataError

FETCH = 40  # Yahoo mixes in other companies, so ask for more than we need
_NOT_A_NAME = {"ltd", "limited", "inc", "corp", "corporation", "company", "co", "plc", "nv", "sa", "ag", "se"}


@dataclass(frozen=True)
class NewsItem:
    title: str
    summary: str
    publisher: str
    date: str
    url: str

    @property
    def text(self) -> str:
        return f"{self.title}. {self.summary}".strip()


def name_pattern(name: str, ticker: str) -> re.Pattern:
    """Matches the start of the name, such as 'Sun Pharma', or the ticker."""
    words = [w for w in re.findall(r"[\w&'-]+", name) if w.casefold() != "the"]
    first, second = (words + ["", ""])[:2]
    if second == "&" and len(words) > 2:
        second = f"& {words[2]}"
    pattern = re.escape(first)
    if second and second.casefold() not in _NOT_A_NAME:
        pattern += r"\s+" + re.escape(second[:5])
    else:
        pattern += r"\b"
    parts = [rf"(?i:\b{pattern})"]
    symbol = ticker.split(".")[0]
    if len(symbol) >= 3:
        parts.append(rf"\b{re.escape(symbol)}\b")
    return re.compile("|".join(parts))


def parse_news(raw: list[dict], name: str, ticker: str) -> list[NewsItem]:
    about = name_pattern(name, ticker)
    items, seen = [], set()
    for entry in raw:
        c = entry.get("content") or {}
        item = NewsItem(
            title=" ".join((c.get("title") or "").split()),
            summary=" ".join((c.get("summary") or "").split()),
            publisher=(c.get("provider") or {}).get("displayName") or "Unknown",
            date=(c.get("pubDate") or "")[:10],
            url=(c.get("canonicalUrl") or {}).get("url") or "",
        )
        if item.title and item.title not in seen and about.search(item.text):
            seen.add(item.title)
            items.append(item)
    return sorted(items, key=lambda i: i.date, reverse=True)


def fetch_news(ticker: str, name: str) -> list[NewsItem]:
    try:
        raw = yf.Ticker(ticker).get_news(count=FETCH)
    except Exception as e:  # yfinance raises many unrelated types
        raise MarketDataError(f"news could not be fetched: {e}") from e
    return parse_news(raw or [], name, ticker)
