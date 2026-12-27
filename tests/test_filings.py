"""Company filings: text from HTML, picking the newest one, and using it in the risk step."""

import asyncio
from datetime import date

import pytest

from deallens.config import load_assumptions
from deallens.data.errors import MarketDataError
from deallens.data.filings import Filing, newest, to_pages
from deallens.stages.risk import find_risks, pick_passages
from tests.test_ticker_mode import FakeLLM, risk_answer

LAWSUIT = "The largest customer, Acme Stores, represented 48% of revenue and has told us it will leave next year."
URL = "https://cdn.yahoofinance.com/prod/sec-filings/1/2/a.htm"


def entry(kind, day, url=URL):
    return {"type": kind, "date": day, "exhibits": {kind: url}}


def test_html_becomes_text_without_hidden_parts():
    html = "<html><head><title>x</title></head><body><ix:header>secret</ix:header><p>One <b>bold</b>\nline</p><td>5</td><td>6</td></body></html>"
    assert to_pages(html) == ["One bold line\n5 6\n"]


def test_long_text_is_cut_between_lines():
    pages = to_pages("".join(f"<p>{'word ' * 100}{i}</p>" for i in range(30)))
    assert len(pages) > 1 and all(len(p) <= 5100 for p in pages) and pages[-1].strip().endswith("29")


def test_newest_yearly_report_wins_over_a_quarterly_one():
    today = date(2026, 12, 27)
    found = newest([entry("10-Q", date(2026, 11, 1)), entry("10-K", date(2026, 3, 1)), entry("10-K", date(2025, 9, 9))], today)
    assert found == ("10-K", date(2026, 3, 1), URL)
    assert newest([entry("10-Q", date(2026, 11, 1)), entry("10-K", date(2023, 3, 1))], today)[0] == "10-Q"
    assert newest([entry("10-K", date(2026, 3, 1), "https://example.com/a.htm")], today) is None


async def risks_with(filing, make_fin, *answers):
    llm = FakeLLM(*answers)
    return await find_risks(make_fin(), "ACME", llm, lambda *_: [], load_assumptions().risk, filing), llm


def test_filing_risks_are_checked_and_named(make_fin):
    filing = Filing("10-K", date(2026, 3, 1), URL, [LAWSUIT])
    risks, _ = asyncio.run(risks_with(lambda _: filing, make_fin, risk_answer(category="customers", quote=LAWSUIT[:60], source_id="P1")))
    assert risks.qual_flags[0].verified and risks.qual_flags[0].source == f"10-K filed on 2026-03-01, {URL}"
    assert risks.filing == "10-K filed on 2026-03-01" and risks.passage_count == 1


@pytest.mark.parametrize("filing", [None, "error"])
def test_a_missing_filing_is_only_noted(make_fin, filing):
    def get(_):
        if filing == "error":
            raise MarketDataError("no answer")
        return None

    risks, llm = asyncio.run(risks_with(get, make_fin))
    assert risks.filing is None and any("filing" in n for n in risks.notes) and not llm.calls


def test_a_big_model_reads_more_passages(make_fin):
    pages = [f"A customer cancelled an order worth ${n} million in 2026 after a dispute." for n in range(40)]
    llm = FakeLLM()
    settings = load_assumptions().risk
    assert len(pick_passages(pages, llm, settings)) == settings.max_passages
    llm.risk_chars = 200_000
    assert len(pick_passages(pages, llm, settings)) == 40
