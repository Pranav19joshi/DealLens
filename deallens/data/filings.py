"""The newest yearly or quarterly report of a company listed in the US, through Yahoo Finance."""

import re
from dataclasses import dataclass
from datetime import date, timedelta
from html.parser import HTMLParser
from urllib.parse import urlparse

import requests
import yfinance as yf

from deallens.data.errors import MarketDataError

YEARLY, QUARTERLY = ("10-K", "20-F", "40-F"), ("10-Q",)
MAX_AGE = timedelta(days=480)  # a yearly report plus the months it takes to write the next one
HOST = "cdn.yahoofinance.com"
MAX_BYTES, TIMEOUT = 40_000_000, 60
PAGE_CHARS = 5000
_BLOCKS = {"p", "div", "tr", "li", "br", "h1", "h2", "h3", "h4", "table"}
_HIDDEN = {"script", "style", "head", "ix:header"}


@dataclass(frozen=True)
class Filing:
    kind: str
    filed: date
    url: str
    pages: list[str]

    @property
    def name(self) -> str:
        return f"{self.kind} filed on {self.filed.isoformat()}"


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag, attrs) -> None:
        if tag in _HIDDEN:
            self.hidden.append(tag)
        elif tag in _BLOCKS:
            self.parts.append("\n")
        elif tag == "td":
            self.parts.append(" ")

    def handle_endtag(self, tag) -> None:
        if self.hidden and tag == self.hidden[-1]:
            self.hidden.pop()
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data) -> None:
        if not self.hidden:
            self.parts.append(data.replace("\n", " "))


def to_pages(html: str) -> list[str]:
    """Plain text, cut between lines into parts of about one page."""
    parser = _Text()
    parser.feed(html)
    pages, page = [], ""
    for line in "".join(parser.parts).splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if not line:
            continue
        if page and len(page) + len(line) > PAGE_CHARS:
            pages.append(page)
            page = ""
        page += f"{line}\n"
    return [*pages, page] if page else pages


def newest(filings: list[dict], today: date) -> tuple[str, date, str] | None:
    """The newest yearly report. It says far more about risks than a quarterly one, which is the fallback."""
    for kinds in (YEARLY, QUARTERLY):
        found = [
            (f["type"], f["date"], url)
            for f in filings
            if f.get("type") in kinds and f.get("date") and today - f["date"] <= MAX_AGE
            and (url := (f.get("exhibits") or {}).get(f["type"])) and urlparse(url).hostname == HOST
            and urlparse(url).scheme == "https"
        ]  # fmt: skip
        if found:
            return max(found, key=lambda f: f[1])
    return None


def fetch_filing(ticker: str) -> Filing | None:
    """None when there is none, as for companies listed only in India."""
    if "." in ticker:  # only US tickers have no exchange ending
        return None
    try:
        found = newest(yf.Ticker(ticker).get_sec_filings() or [], date.today())
        if found is None:
            return None
        kind, filed, url = found
        reply = requests.get(url, timeout=TIMEOUT, headers={"User-Agent": "Mozilla/5.0 (compatible; DealLens)"}, allow_redirects=False)
        reply.raise_for_status()
        if len(reply.content) > MAX_BYTES:
            raise ValueError("the file is too large")
        pages = to_pages(reply.content.decode("utf-8", errors="replace"))
    except Exception as e:  # yfinance raises many unrelated types
        raise MarketDataError(f"the company's filing could not be fetched: {e}") from e
    return Filing(kind, filed, url, pages) if pages else None
