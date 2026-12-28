"""The ticker pipeline end to end, with fake Yahoo data and a fake LLM."""

import asyncio
import json
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from deallens.data import fx
from deallens.data.errors import MarketDataError
from deallens.data.market import CompanyData, PeriodFigures, UnsupportedCompany, YahooSource, same_company
from deallens.data.news import NewsItem, parse_news
from deallens.llm.base import LLMError, ask
from deallens.llm.gemini import GeminiProvider
from deallens.pipeline import RunFailed, run_ticker
from deallens.schemas import ELSEWHERE, Financials, MarketCheck, PeerIdea, PeerIdeas, PeerJudgements, PeerSet, Risks, Status, Valuation, Verdict
from deallens.stages.extract import financials_from_market
from deallens.stages.peers import build_candidate
from deallens.stages.risk import shorten

RATES = {("EUR", "USD"): 2, ("GBP", "USD"): 1.25, ("GBP", "INR"): 110, ("INR", "USD"): 0.01, ("USD", "INR"): 100}


def rate(source, target):
    return 1.0 if source == target else RATES[source, target]


def company(ticker, name=None, listing="IN", currency="INR", price_currency="INR", cap=12e9, **changes):
    figures = dict(
        period_type="FY", period_end=date(2026, 3, 31), revenue=5e9, revenue_prior=4.4e9,
        operating_income=0.75e9, da=0.15e9, ebitda_prior=0.8e9, interest_expense=0.05e9,
        tax_rate=0.25, net_income=0.5e9, capex=0.2e9,
    )
    base = dict(
        ticker=ticker, name=name or f"{ticker} Limited", summary="Makes things", industry="Machinery",
        listing_country=listing, home_country=listing, currency=currency, price_currency=price_currency,
        market_cap=cap, beta=1.1, total_debt=1e9, cash=0.4e9, minority_interest=0.1e9,
        figures=PeriodFigures(**figures),
    )
    return CompanyData(**{**base, **changes})


class FakeSource:
    def __init__(self, *companies, errors=None, search=None):
        self.companies = {c.ticker: c for c in companies}
        self.search = search or {}
        self.errors = errors or {}

    def fetch(self, ticker):
        if ticker in self.errors:
            raise self.errors[ticker]
        if ticker not in self.companies:
            raise MarketDataError("ticker not found")
        return self.companies[ticker]

    def find_ticker(self, name, like):
        return self.search.get(name)


class FakeLLM:
    name, model, tokens, document_chars, risk_chars = "fake", "fake-1", 0, 20_000, 0

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []
        self.checks, self.businesses = [], {}  # the peer check is answered by itself: "same" unless set

    async def run(self, prompt, text, schema):
        if schema is PeerJudgements:
            self.checks.append((prompt, text))
            found = [(c["id"], self.businesses.get(c["name"], "same")) for c in json.loads(text)["companies"]]
            return PeerJudgements.model_validate({"companies": [{"id": i, "business": b, "why": f"It is {b}"} for i, b in found]})
        self.calls.append((prompt, text))
        return schema.model_validate_json(self.answers.pop(0))


def ideas(*tickers, names=None):
    """Names follow the fake companies, unless given."""

    def name(t):
        default = "Target Limited" if t in ("TGT", "TARGET.NS") else f"{t.strip().upper()} Limited"
        return (names or {}).get(t, default)

    return json.dumps({"peers": [{"ticker": t, "name": name(t), "why_similar": "Same business"} for t in tickers]})


PEERS = [f"P{i}.NS" for i in range(7)]
NEWS = [
    NewsItem("Target Limited sued by its largest customer", "The claim covers 3 contracts.", "Reuters", "2026-12-01", "https://example.com/a"),
    NewsItem("Target Limited opens a plant", "It will make more things.", "Mint", "2026-11-01", "https://example.com/b"),
]


def risk_answer(**changes):
    flag = dict(
        category="legal", severity="high", summary="A key customer is suing", quote="sued by its largest customer",
        source_id="N1", protection="Seller covers the lawsuit",
    )
    return json.dumps({"flags": [{**flag, **changes}]})


def memo_answer(**changes):
    parts = dict(
        summary="Target Limited makes things.",
        valuation="The fair value is {{blended.mid}}, based on {{peer_count}} peers.",
        risks="There are {{risk.high_count}} serious risks.",
        next_steps=["Read the claim."],
    )
    return json.dumps({**parts, **changes})


@pytest.fixture
def source():
    peers = [company(t, cap=(10 + i) * 1e9) for i, t in enumerate(PEERS)]
    return FakeSource(
        company("TARGET.NS", "Target Limited"),
        company("TGT", "Target Limited", listing="US"),
        *peers,
        errors={"BANK.NS": UnsupportedCompany("bank or insurer")},
    )


def run(tmp_path, source, llm, ticker="TARGET.NS", news=(), **kwargs):
    return asyncio.run(run_ticker(ticker, llm, source, rate, lambda ticker, name: list(news), runs_dir=tmp_path, **kwargs))


def load(folder, name, model):
    return model.model_validate_json((folder / name).read_text(encoding="utf-8"))


def test_full_run(tmp_path, source):
    llm = FakeLLM(ideas(*PEERS, "TGT", "TARGET.NS", "MADEUP.NS", "BANK.NS", " p0.ns "), memo_answer())
    folder, valuation = run(tmp_path, source, llm, asking_price=98765.4)

    fin = load(folder, "financials.json", Financials)
    assert (fin.revenue, fin.ebitda, fin.unit_scale) == (500, pytest.approx(90), "crore")
    assert fin.confirmed and "gross_profit is missing" in fin.flags

    peers = load(folder, "peers.json", PeerSet)
    assert {p.ticker for p in peers.selected} == set(PEERS)
    # The target itself never appears, not even as a foreign listing.
    assert {e.ticker for e in peers.excluded} == {"MADEUP.NS", "BANK.NS"}

    # Middle peer: cap 13 + debt 1 - cash 0.4 + minority 0.1, over EBITDA 0.9 (all bn).
    assert valuation.comps.multiple.mid == pytest.approx(13.7 / 0.9)
    # Equity takes off net debt of 60 and minority interest of 10 crore.
    assert valuation.comps.equity.mid == pytest.approx(1370 - 70)
    assert load(folder, "valuation.json", Valuation) == valuation
    assert load(folder, "market_check.json", MarketCheck).market_cap == pytest.approx(1200)

    status = load(folder, "status.json", Status)
    assert {s.state for s in status.stages.values()} == {"done"}
    events = [json.loads(line)["event"] for line in (folder / "events.jsonl").read_text().splitlines()]
    assert events == ["stage_started", "stage_done"] * 7 + ["complete"]


def test_llm_never_sees_price_or_market_cap(tmp_path, source):
    llm = FakeLLM(ideas(*PEERS), risk_answer(), memo_answer())
    run(tmp_path, source, llm, news=NEWS, asking_price=98765.4)
    # Only the memo, written after the verdict, may see the price.
    sent = " ".join(part for call in llm.calls[:2] + llm.checks for part in call).replace(",", "")
    assert "98765" in " ".join(llm.calls[2]).replace(",", "")
    assert "98765" not in sent
    assert "1200" not in sent  # market cap in crore
    assert "Target Limited" in sent


def test_full_memo(tmp_path, source):
    llm = FakeLLM(ideas(*PEERS), risk_answer(), memo_answer())
    folder, valuation = run(tmp_path, source, llm, news=NEWS, asking_price=700)
    risks, verdict = load(folder, "risks.json", Risks), load(folder, "verdict.json", Verdict)
    assert risks.qual_flags[0].verified and "Reuters" in risks.qual_flags[0].source
    assert risks.protections == ["Seller covers the lawsuit"]
    assert risks.risk_tier == "Medium" and verdict.verdict == "Buy with Protections"

    memo = (folder / "deal_memo.md").read_text(encoding="utf-8")
    assert "**Verdict: Buy with Protections**" in memo and "{{" not in memo
    assert f"The fair value is INR {valuation.blended.mid:,.0f} crore, based on 7 peers." in memo
    assert "Risk: Medium (only financial ratios and recent news were checked)" in memo
    assert "INR 700 crore" in memo and "sued by its largest customer" in memo


@pytest.mark.parametrize(
    "changes",
    [
        {"quote": "a quote that was never in the news"},
        {"source_id": "N2"},  # real words, wrong story
        {"source_id": "N9"},
        {"summary": "A customer is suing over 7 contracts"},  # the story says 3
    ],
)
def test_unverified_flags_are_shown_but_not_counted(tmp_path, source, changes):
    folder, _ = run(tmp_path, source, FakeLLM(ideas(*PEERS), risk_answer(**changes), memo_answer()), news=NEWS)
    risks = load(folder, "risks.json", Risks)
    assert not risks.qual_flags[0].verified and risks.risk_tier == "Low"
    memo = (folder / "deal_memo.md").read_text(encoding="utf-8")
    assert "unverified, not counted" in memo
    # No deal term may rest on a risk that failed the check.
    assert risks.protections == [] and "Seller covers" not in memo


def test_long_stories_are_cut_between_words():
    assert shorten("short", 10) == "short"
    assert shorten("reportedly weighed it", 13) == "reportedly"
    assert shorten("worth 12.5 crore", 10) == "worth 12.5"


def test_deal_term_with_a_number_is_left_out(tmp_path, source):
    llm = FakeLLM(ideas(*PEERS), risk_answer(protection="Hold back 10% of the price"), memo_answer())
    folder, _ = run(tmp_path, source, llm, news=NEWS)
    assert load(folder, "risks.json", Risks).protections == []


def test_wrong_peer_tickers_are_repaired_by_name(tmp_path, source):
    source.search = {"P6.NS Limited": "P6.NS"}
    names = {"WRONG.NS": "P6.NS Limited", "P5.NS": "P6.NS Limited", "GONE.NS": "Gone Limited", "P4.NS": "Someone Else"}
    folder, _ = run(tmp_path, source, FakeLLM(ideas(*PEERS[:4], *names, names=names), memo_answer()))
    peers = load(folder, "peers.json", PeerSet)
    # A missing ticker, and a real one with another company's name, both lead to P6, which counts once.
    assert sorted(p.ticker for p in peers.selected) == [*PEERS[:4], "P6.NS"]
    assert "found by name" in " ".join(f for p in peers.selected for f in p.flags)
    reasons = {e.ticker: e.reason for e in peers.excluded}
    assert "not found" in reasons["GONE.NS"] and "belongs to P4.NS Limited, not Someone Else" in reasons["P4.NS"]


@pytest.mark.parametrize(
    "a, b, same",
    [
        ("Wipro", "Wipro Limited", True),
        ("VF Corp", "V.F. Corporation", True),
        ("Nestle India", "Nestl\u00e9 India Limited", True),
        ("IBM", "International Business Machines Corporation", True),
        ("Dr Reddy's Labs", "Dr. Reddy's Laboratories Limited", True),
        ("The Coca-Cola Company", "Coca-Cola Co", True),
        ("Hindustan Unilever", "Hindustan Aeronautics Limited", False),
        ("Hanesbrands", "Harbor Metals Inc.", False),
        ("", "Wipro Limited", False),
    ],
)
def test_same_company(a, b, same):
    assert same_company(a, b) is same


def test_find_ticker_stays_on_the_same_exchange(monkeypatch):
    quotes = [
        {"symbol": "WIT", "quoteType": "EQUITY", "longname": "Wipro Limited"},
        {"symbol": "WIPROFUT.NS", "quoteType": "FUTURE", "longname": "Wipro Limited"},
        {"symbol": "WIPRO.NS", "quoteType": "EQUITY", "longname": "Wipro Limited"},
    ]
    monkeypatch.setattr("deallens.data.market.yf.Search", lambda *a, **k: SimpleNamespace(quotes=quotes))
    assert YahooSource().find_ticker("Wipro", "WIT.NS") == "WIPRO.NS"
    assert YahooSource().find_ticker("Wipro", "WPRO") == "WIT"
    assert YahooSource().find_ticker("Wipro", "WIPRO.L") is None


def test_no_news_means_no_risk_call(tmp_path, source):
    llm = FakeLLM(ideas(*PEERS), memo_answer())
    folder, _ = run(tmp_path, source, llm)
    assert len(llm.calls) == 2
    assert "no recent news" in " ".join(load(folder, "risks.json", Risks).notes)


@pytest.mark.parametrize(
    "bad, reason",
    [
        ({"valuation": "It is worth 45 crore."}, "typed outside placeholders"),
        ({"risks": "See {{risk.q1.quote}}."}, "unknown placeholder"),
        ({"summary": "This is a Hard Pass."}, "the verdict is Valuation Only"),
    ],
)
def test_bad_memo_is_sent_back_with_the_reason(tmp_path, source, bad, reason):
    llm = FakeLLM(ideas(*PEERS), memo_answer(**bad), memo_answer())
    run(tmp_path, source, llm)
    assert reason in llm.calls[2][0]


def test_memo_with_stray_numbers_twice_loses_only_those_sentences(tmp_path, source):
    bad = memo_answer(valuation="It is worth 45 crore. The price is {{price_position}}. The value is {{blended.mid}}.", risks="Half of sales, 50%, come from one buyer.")
    folder, _ = run(tmp_path, source, FakeLLM(ideas(*PEERS), bad, bad))
    memo = (folder / "deal_memo.md").read_text(encoding="utf-8")
    assert "45 crore" not in memo and "price_position" not in memo and "50%" not in memo
    assert "The value is INR" in memo and "The risks found are listed below." in memo


def test_memo_that_stays_bad_fails_but_keeps_the_verdict(tmp_path, source):
    bad = memo_answer(valuation="This is a Hard Pass.")
    with pytest.raises(RunFailed, match="memo failed"):
        run(tmp_path, source, FakeLLM(ideas(*PEERS), bad, bad))
    folder = next(tmp_path.iterdir())
    assert (folder / "verdict.json").exists() and not (folder / "deal_memo.md").exists()


def test_news_keeps_only_stories_about_the_company():
    def story(title, summary=""):
        return {"content": {"title": title, "summary": summary, "pubDate": "2026-12-01T00:00:00Z"}}

    def kept(name, ticker, *titles):
        return [n.title for n in parse_news([story(t) for t in titles], name, ticker)]

    sun = ("Sun Pharma's profit jumps", "The sun is shining", "Sunrise Pharma files a claim", "Sun Pharma's profit jumps")
    assert kept("Sun Pharmaceutical Industries Limited", "SUNPHARMA.NS", *sun) == [sun[0]]
    assert kept("Infosys Limited", "INFY.NS", "INFY rises", "Infosys wins a deal", "TCS falls") == ["INFY rises", "Infosys wins a deal"]
    assert kept("Hindustan Unilever Limited", "HINDUNILVR.NS", "Hindustan Aeronautics wins") == []
    assert kept("The Coca-Cola Company", "KO", "Coca-Cola recalls cans", "KO for the champion") == ["Coca-Cola recalls cans"]
    assert parse_news([{}, {"content": {"title": None}}], "Infosys Limited", "INFY.NS") == []


def test_failure_is_recorded_and_finished_files_are_kept(tmp_path, source):
    with pytest.raises(RunFailed, match="peers failed"):
        run(tmp_path, source, FakeLLM("not json", "still not json"))
    folder = next(tmp_path.iterdir())
    status = load(folder, "status.json", Status)
    assert status.stages["peers"].state == "failed" and status.stages["valuation"].state == "pending"
    assert (folder / "financials.json").exists()


def test_bank_target_fails_clearly(tmp_path, source):
    with pytest.raises(RunFailed, match="bank or insurer"):
        run(tmp_path, source, FakeLLM(), ticker="bank.ns")


def test_other_currencies_are_converted_to_dollars_with_a_note(tmp_path):
    # Shares in pounds, statements in euros, like some European companies.
    target = company("TOY", currency="EUR", price_currency="GBP", listing="GB", cap=8e9, expected_growth=0.1)
    source = FakeSource(target, *(company(t, cap=(10 + i) * 1e9) for i, t in enumerate(PEERS)))
    folder, valuation = run(tmp_path, source, FakeLLM(ideas(*PEERS), memo_answer()), ticker="TOY", asking_price=6000)
    saved = {name: json.loads((folder / f"{name}.json").read_text(encoding="utf-8")) for name in ("deal", "financials", "market_check")}
    fin = saved["financials"]
    assert (fin["currency"], fin["unit_scale"], fin["revenue"], fin["total_debt"]) == ("USD", "million", 10000, 2000)
    assert (fin["tax_rate"], fin["expected_growth"]) == (0.25, 0.1)  # shares of something don't change
    assert saved["market_check"]["market_cap"] == 10000 and saved["deal"]["asking_price_equity"] == 6000
    assert ELSEWHERE in fin["flags"] and "1 EUR = 2 USD" in fin["flags"][1]
    assert valuation.blended.mid > 0


@pytest.mark.parametrize("listing, based_in, noted", [("IN", "India", False), ("US", "United States", False), ("US", "Sweden", True), ("JP", "Japan", True)])
def test_note_for_companies_from_elsewhere(listing, based_in, noted):
    fin = financials_from_market(company("X", currency="USD", listing=listing, based_in=based_in))
    assert (ELSEWHERE in fin.flags) is noted


def test_missing_exchange_rates_go_through_the_dollar(monkeypatch):
    known = {("SAR", "USD"): 0.25, ("USD", "INR"): 100.0}
    monkeypatch.setattr(fx, "_latest", lambda a, b: known.get((a, b)))
    fx.get_rate.cache_clear()
    assert fx.get_rate("SAR", "INR") == 25
    with pytest.raises(MarketDataError, match="no XYZ/INR"):
        fx.get_rate("XYZ", "INR")
    fx.get_rate.cache_clear()


def test_market_cap_is_converted_to_the_reporting_currency():
    # Trades in rupees, reports in dollars, like Infosys.
    c = company("X.NS", currency="USD", price_currency="INR", cap=1200e9)
    candidate = build_candidate(PeerIdea(ticker="X.NS", name="X", why_similar=""), c, "INR", 500e9, rate)
    assert candidate.peer.ev_ebitda == pytest.approx((12 + 1 - 0.4 + 0.1) / 0.9)
    assert candidate.peer.fx_rate == 0.01
    assert candidate.revenue_vs_target == pytest.approx(1.0)  # USD 5bn = INR 500bn


# --- LLM layer ---


def test_invalid_answer_is_retried_once_with_the_error():
    llm = FakeLLM('{"wrong": 1}', ideas("A"))
    result = asyncio.run(ask(llm, "PROMPT", "text", PeerIdeas))
    assert result.peers[0].ticker == "A"
    assert "last answer was invalid" in llm.calls[1][0] and "wrong" in llm.calls[1][0]


def test_two_invalid_answers_fail():
    with pytest.raises(LLMError, match="invalid answer twice"):
        asyncio.run(ask(FakeLLM("{}", "{}"), "PROMPT", "text", PeerIdeas))


def test_gemini_needs_a_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", " ")
    with pytest.raises(LLMError, match="GEMINI_API_KEY is empty"):
        GeminiProvider()


def test_gemini_request_has_no_tools_and_isnt_stored():
    sent = {}

    async def create(**kwargs):
        sent.update(kwargs)
        return SimpleNamespace(output_text=ideas("A"))

    provider = GeminiProvider(api_key="test", model="test-model")
    provider._client = SimpleNamespace(aio=SimpleNamespace(interactions=SimpleNamespace(create=create)))
    assert asyncio.run(provider.run("PROMPT", "text", PeerIdeas)).peers[0].ticker == "A"
    assert "tools" not in sent and sent["store"] is False
    assert sent["response_format"]["schema"] == PeerIdeas.model_json_schema()


def test_gemini_empty_answer_counts_as_invalid():
    async def create(**kwargs):
        return SimpleNamespace(output_text=None)

    provider = GeminiProvider(api_key="test")
    provider._client = SimpleNamespace(aio=SimpleNamespace(interactions=SimpleNamespace(create=create)))
    with pytest.raises(ValidationError):
        asyncio.run(provider.run("PROMPT", "text", PeerIdeas))


@pytest.mark.parametrize(
    "code, message, calls",
    [
        (429, "problem", 5),
        (429, "problem: 20 requests per day", 1),
        (503, "problem", 5),
        (None, "problem", 5),
        (400, "problem", 1),
    ],
)
def test_gemini_waits_only_for_temporary_errors(monkeypatch, code, message, calls):
    made = []

    class Failure(Exception):
        status_code = code

    async def create(**kwargs):
        made.append(1)
        raise Failure(message)

    async def no_wait(seconds):
        pass

    monkeypatch.setattr("deallens.llm.base.asyncio.sleep", no_wait)
    provider = GeminiProvider(api_key="test")
    provider._client = SimpleNamespace(aio=SimpleNamespace(interactions=SimpleNamespace(create=create)))
    with pytest.raises(LLMError, match="problem"):
        asyncio.run(provider.run("PROMPT", "text", PeerIdeas))
    assert len(made) == calls

def test_gemini_sdk_adds_no_retries_of_its_own(monkeypatch):
    requests = []

    class Busy(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(self.path)
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.send_response(503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Busy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr("deallens.llm.base.RETRY_WAITS", ())
    try:
        with pytest.raises(LLMError, match="Gemini error"):
            asyncio.run(GeminiProvider(api_key="test").run("PROMPT", "text", PeerIdeas))
    finally:
        server.shutdown()
        server.server_close()
    assert len(requests) == 1


def test_peers_are_checked_against_their_real_descriptions(tmp_path, source):
    llm = FakeLLM(ideas(*PEERS), memo_answer())
    llm.businesses = {"P0.NS Limited": "unrelated", "P1.NS Limited": "close"}
    folder, _ = run(tmp_path, source, llm)
    peers = PeerSet.model_validate_json((folder / "peers.json").read_text(encoding="utf-8"))
    assert "Machinery. Makes things" in llm.checks[0][1]
    assert [e.reason for e in peers.excluded if e.ticker == "P0.NS"] == ["Different business: It is unrelated"]
    assert [p.business for p in peers.selected if p.ticker == "P1.NS"] == ["close"]
