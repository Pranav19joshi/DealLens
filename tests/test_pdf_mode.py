"""PDF mode end to end, with PDFs made here and a fake LLM. No network."""

import json

import pytest
from fastapi.testclient import TestClient
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from test_api import wait
from test_ticker_mode import PEERS, FakeLLM, FakeSource, company, ideas, memo_answer, rate, risk_answer

from api.main import create_app
from deallens.config import load_assumptions
from deallens.data.errors import MarketDataError
from deallens.data.pdf import REMOVED, Page, PdfError, find_statements, in_batches, printed_unit, read_pages, remove_prices, risk_passages
from deallens.pipeline import execute
from deallens.schemas import PdfDraft, PdfFigures, ReadAnswer, ReadFigure, RiskIdeas
from deallens.stages.read_pdf import add_up, amount, before_exceptional, draft_financials, operating_profit, to_figures
from deallens.stages.risk import check_answer, check_flag

ABOUT = """Quiet Pumps Private Limited
Annual report
Asking price: INR 777.25 crore for all the shares
Business overview
The company designs and manufactures water pumps. It sells its products to customers on farms.
The largest customer accounted for 41% of revenue in the year, and its contract ends soon.
A disputed claim against the company for unpaid royalties is still before the court."""
PROFIT = """Quiet Pumps Private Limited
Statement of Profit and Loss
(Rs. in lakhs) March 31, 2026 March 31, 2025
Revenue from operations 21 50,000.00 44,000.00
Other income 22 1,000.00 900.00
Total expenses 43,900.00 38,900.00
Finance costs 500.00 450.00
Profit before exceptional items and tax 7,100.00 6,000.00
Exceptional items (600.00) -
Profit before tax 6,500.00 6,000.00
Total tax expense 1,625.00 1,500.00
Profit for the year 4,875.00 4,500.00
Earnings per equity share, basic 9.75 9.00"""
BALANCE = """Quiet Pumps Private Limited
Balance Sheet (Rs. in lakhs)
Inventories 4,000.00 3,500.00
Trade receivables 6,000.00 5,200.00
Loans 700.00 650.00
Cash and cash equivalents 900.00 800.00
Bank balances other than above 1,100.00 1,000.00
Total assets 40,000.00 36,000.00
Total equity 24,000.00 20,000.00
Borrowings 3,000.00 3,500.00
Lease liabilities 250.00 300.00
Trade payables 5,000.00 4,400.00"""
CASH = """Quiet Pumps Private Limited
Statement of Cash Flows (Rs. in lakhs)
Depreciation and amortisation 1,500.00 1,300.00
Net cash from operating activities 6,000.00 5,000.00
Purchase of property, plant and equipment (2,200.00) (1,900.00)
Net cash used in investing activities (2,100.00) (1,800.00)
Net cash used in financing activities (3,800.00) (3,000.00)
Net increase in cash 100.00 200.00"""


def make_pdf(path, *pages, **options):
    c = canvas.Canvas(str(path), pagesize=A4, **options)
    for text in pages:
        for i, line in enumerate(text.splitlines()):
            c.drawString(40, 800 - 16 * i, line)
        c.showPage()
    c.save()
    return path


def fig(field, label, page, current, prior=None):
    return {"field": field, "label": label, "page": page, "current": current, "prior": prior}


FIGURES = [
    fig("revenue", "Revenue from operations", 2, "50,000.00", "44,000.00"),
    fig("other_income", "Other income", 2, "1,000.00", "900.00"),
    fig("finance_costs", "Finance costs", 2, "500.00", "450.00"),
    fig("profit_before_tax", "Profit before tax", 2, "6,500.00", "6,000.00"),
    fig("tax", "Total tax expense", 2, "1,625.00", "1,500.00"),
    fig("net_income", "Profit for the year", 2, "4,875.00", "4,500.00"),
    fig("cash_equivalents", "Cash and cash equivalents", 3, "900.00", "800.00"),
    fig("bank_balances", "Bank balances other than above", 3, "1,100.00", "1,000.00"),
    fig("borrowings", "Borrowings", 3, "3,000.00", "3,500.00"),
    fig("borrowings", "Loans", 3, "700.00", "650.00"),
    fig("lease_liabilities", "Lease liabilities", 3, "250.00", "300.00"),
    fig("depreciation", "Depreciation and amortisation", 4, "1,500.00", "1,300.00"),
    fig("operating_cash_flow", "Net cash from operating activities", 4, "6,000.00", "5,000.00"),
    fig("capex", "Purchase of property, plant and equipment", 4, "(2,200.00)", "(1,900.00)"),
]


def read_answer(figures=FIGURES, **changes):
    facts = dict(
        company_name="Quiet Pumps Private Limited", business_summary="Makes water pumps for farms.", country="IN",
        is_listed=False, currency="INR", unit="lakh", period_end="2026-03-31", figures=figures,
    )  # fmt: skip
    return json.dumps({**facts, **changes})


RISK = risk_answer(
    category="customers", summary="One customer brings in much of the revenue",
    quote="The largest customer accounted for 41% of revenue", source_id="P1",
)  # fmt: skip


# --- reading and picking pages ---


def test_statement_pages_are_found(tmp_path):
    pages = read_pages(make_pdf(tmp_path / "a.pdf", ABOUT, PROFIT, BALANCE, CASH))
    assert find_statements(pages) == {"pl": [2], "bs": [3], "cf": [4]}
    assert {printed_unit(p) for p in pages[1:]} == {"lakh"}


def test_consolidated_statements_win():
    alone = PROFIT.replace("Statement of", "Standalone Statement of")
    both = PROFIT.replace("Statement of", "Consolidated Statement of")
    assert find_statements([alone, both])["pl"] == [2] and find_statements([both, alone])["pl"] == [1]


@pytest.mark.parametrize(
    "text, unit",
    [("(` in Crores)", "crore"), ("(In millions, except per share)", "million"), ("₹ lakhs", "lakh"), ("(in thousands)", "thousand"), ("Pumps", None)],
)
def test_printed_unit(text, unit):
    assert printed_unit(text) == unit


def test_unusable_pdfs_are_explained(tmp_path):
    with pytest.raises(PdfError, match="no readable text"):
        read_pages(make_pdf(tmp_path / "scan.pdf", ""))
    with pytest.raises(PdfError, match="password"):
        read_pages(make_pdf(tmp_path / "locked.pdf", ABOUT, encrypt="secret"))
    (tmp_path / "bad.pdf").write_bytes(b"%PDF-1.4 nothing here")
    with pytest.raises(PdfError, match="can't be opened|no readable text"):
        read_pages(tmp_path / "bad.pdf")


def test_batches_respect_the_limit_and_lose_nothing():
    pages = [Page(1, "pl", "row one\n" * 50), Page(2, "bs", "row two\n" * 10), Page(3, "cf", "x" * 30)]
    batches = in_batches(pages, 200)
    assert all(sum(len(p.text) for p in b) <= 200 for b in batches)
    assert "".join(p.text for b in batches for p in b).count("row one") == 50


# --- the asking price ---


def test_asking_price_is_removed():
    pages, mentions = remove_prices([ABOUT, PROFIT])
    assert "777" not in pages[0] and REMOVED in pages[0]
    assert mentions == ["Asking price: INR 777.25 crore for all the shares"]
    assert pages[1] == PROFIT  # the statements stay as they are


def test_price_on_the_next_line_and_typed_price_are_removed():
    pages, mentions = remove_prices(["Asking price\nRs. 500 crore\nFounded in 1990"])
    assert "500" not in pages[0] and "1990" in pages[0] and mentions == ["Rs. 500 crore"]
    # The owner hopes for the typed price, written in another unit. The same bare number in a table stays.
    pages, _ = remove_prices(["The owner hopes for about ₹5 billion.\nRevenue 500 450"], price=5e9)
    assert pages[0].splitlines()[1] == "Revenue 500 450" and "5 billion" not in pages[0]


# --- checking what the LLM read ---


def answer(*figures):
    return ReadAnswer.model_validate_json(read_answer(list(figures)))


@pytest.mark.parametrize(
    "text, value", [("(1,234.5)", -1234.5), ("1,47,411.39", 147411.39), ("-", 0), ("—", 0), ("$ 12", 12), ("", None), (None, None), ("12 34", None)]
)
def test_amounts(text, value):
    assert amount(text) == value


def test_invented_numbers_are_left_out():
    page = Page(2, "pl", PROFIT)
    values, sources, warnings = add_up([(answer(fig("revenue", "Revenue", 2, "99,999.00")), [page])])
    assert values == {} and sources == [] and "isn't in the PDF" in warnings[0]
    values, _, warnings = add_up([(answer(fig("revenue", "Revenue from operations", 2, "50,000.00", "12.00")), [page])])
    assert values["revenue"] == (50000, None) and "last year" in warnings[0]


def test_loans_given_out_are_not_debt_and_missed_rows_are_reported():
    page = Page(3, "bs", BALANCE)
    rows = [f for f in FIGURES if f["page"] == 3 and f["field"] != "lease_liabilities"]
    values, _, warnings = add_up([(answer(*rows), [page])])
    assert values["debt"] == (3000, 3500) and values["cash"] == (2000, 1800)
    assert len(warnings) == 1 and "Lease liabilities" in warnings[0]


def test_short_term_investments_are_reported_but_long_term_ones_are_not():
    text = BALANCE.replace("Inventories", "Non-current assets\nInvestments 90.00 80.00\nCurrent assets\ni) Investments 1,327.48 1,702.78\nInventories")
    _, _, warnings = add_up([(answer(*[f for f in FIGURES if f["page"] == 3]), [Page(3, "bs", text)])])
    assert len(warnings) == 1 and "1,327.48" in warnings[0]


def test_consolidated_column_is_used():
    text = "STAND ALONE CONSOLIDATED\nCash and cash equivalents 26.68 56.55 60.92 80.24"
    values, _, _ = add_up([(answer(fig("cash_equivalents", "Cash and cash equivalents", 2, "26.68", "56.55")), [Page(2, "bs", text)])])
    assert values["cash"] == (60.92, 80.24)


def test_operating_profit_is_worked_out():
    answers = [(answer(*FIGURES), [Page(2, "pl", PROFIT), Page(3, "bs", BALANCE), Page(4, "cf", CASH)])]
    # The LLM missed the row before exceptional items, so it is read from the page.
    found = before_exceptional(answers)
    assert (found.current, found.prior) == ("7,100.00", "6,000.00")
    answers[0][0].figures.append(found)
    values, _, _ = add_up(answers)
    assert operating_profit(values, 0) == 7100 + 500 - 1000 and operating_profit(values, 1) == 6000 + 450 - 900
    # Nike prints net interest and other income as negative costs.
    page = Page(1, "pl", "Interest (income) expense, net (50) (107)\nOther (income) expense, net (53) (76)\nIncome before income taxes 3,900 3,885")
    nike = answer(
        fig("finance_costs", "Interest (income) expense, net", 1, "(50)", "(107)"),
        fig("other_income", "Other (income) expense, net", 1, "(53)", "(76)"),
        fig("profit_before_tax", "Income before income taxes", 1, "3,900", "3,885"),
    )
    values, _, _ = add_up([(nike, [page])])
    assert operating_profit(values, 0) == 3797 and to_figures(values).interest_expense is None


def draft(**changes):
    figures = dict(revenue=50000, revenue_prior=44000, ebit=6600, da=1500, profit_before_tax=6500, tax=1625, operating_cash_flow=6000, capex=2200)
    base = dict(company_name="Quiet Pumps", business_summary="Pumps", country="IN", is_private=True, currency="INR", unit="lakh", period_end="2026-03-31")
    return PdfDraft(**{**base, **changes, "figures": PdfFigures(**{**figures, **changes.get("figures", {})})})


def test_confirmed_figures_become_financials():
    settings = load_assumptions().validation
    fin, checks = draft_financials(draft(), [], settings)
    assert checks.ok and fin.unit_scale == "crore"
    assert (fin.revenue, fin.ebitda, fin.fcf, fin.tax_rate) == (500, pytest.approx(81), pytest.approx(38), 0.25)
    fin, _ = draft_financials(draft(figures={"da": None, "printed_ebitda": 8000}), [], settings)
    assert (fin.ebitda, fin.da) == (pytest.approx(80), pytest.approx(14))
    fin, checks = draft_financials(draft(unit=None, period_end=None), [], settings)
    assert fin is None and len(checks.errors) == 2
    _, checks = draft_financials(draft(figures={"revenue": None}), [], settings)
    assert checks.errors == ["Revenue is missing"]


def test_other_currencies_become_us_dollars():
    settings = load_assumptions().validation

    def rate(source, target):
        assert (source, target) == ("GBP", "USD")
        return 1.25

    pounds = draft(currency="GBP", country="GB", unit="thousand")
    fin, checks = draft_financials(pounds, [], settings, rate)
    assert checks.ok and (fin.currency, fin.unit_scale, fin.revenue, fin.ebitda) == ("USD", "million", 62.5, pytest.approx(10.125))
    assert fin.tax_rate == 0.25 and "1 GBP = 1.25 USD" in fin.flags[-1]  # shares of something don't change

    def no_rate(source, target):
        raise MarketDataError("Yahoo is down")

    fin, checks = draft_financials(pounds, [], settings, no_rate)
    assert fin is None and "can't be converted" in checks.errors[0]
    fin, _ = draft_financials(draft(), [], settings, no_rate)  # rupees stay rupees
    assert fin.currency == "INR"


@pytest.mark.parametrize(
    "text, unit",
    [("Group income statement 2026 £'000 2025 £’000", "thousand"), ("2026 £m 2025 £m", "million"), ("Amounts in £ millions", "million"),
     ("Revenue rose to £3m", None), ("2026 £ 2025 £", None)],
)  # fmt: skip
def test_british_units(text, unit):
    assert printed_unit(text) == unit


@pytest.mark.parametrize("text, value", [("£1,234", 1234), ("-£50", -50), ("(£50)", -50), ("£-", 0)])
def test_pound_amounts(text, value):
    assert amount(text) == value


@pytest.mark.parametrize("tax, net, used", [(-995, 2985, 995), (-995, 4975, -995), (995, 2985, 995)])
def test_tax_in_brackets_is_a_cost_unless_profit_grew(tax, net, used):
    assert to_figures({"profit_before_tax": (3980, None), "tax": (tax, None), "net_income": (net, None)}).tax == used


def test_risk_passages_prefer_facts_over_standard_wording():
    standard = "Our objectives are to obtain reasonable assurance about whether the statements are free from material misstatement due to fraud or error."
    found = risk_passages([standard, ABOUT], 5, 700)
    assert [n for n, _ in found] == [2] and "41%" in found[0][1]


def test_quotes_may_run_over_passages_but_not_skip_words():
    page = "The largest customer accounted for 41% of\nrevenue in the year, and its contract ends soon."

    def verified(quote):
        idea = RiskIdeas.model_validate_json(risk_answer(category="customers", summary="One customer", quote=quote, source_id="P1")).flags[0]
        return check_flag(idea, {"P1": page}, {"P1": "x"}).verified

    assert verified("customer accounted for 41% of revenue in the year.")  # the full stop is the model's own
    assert not verified("The largest customer ... contract ends soon")
    assert not verified("The largest customer accounted for 4")


# --- the whole run ---


class App:
    def __init__(self, tmp_path):
        self.scripts, self.llms = [], []
        self.source = FakeSource(*(company(t, cap=(10 + i) * 1e9) for i, t in enumerate(PEERS)))
        self.app = create_app(tmp_path, self.provider, self.work, tmp_path / "none", rate)

    def provider(self):
        self.llms.append(FakeLLM(*(self.scripts.pop(0) if self.scripts else [])))
        return self.llms[-1]

    async def work(self, run, llm):
        def no_news(ticker, name):
            raise AssertionError("PDF runs don't read news")

        await execute(run, llm, self.source, rate, no_news)


@pytest.fixture
def app(tmp_path):
    return App(tmp_path / "runs")


@pytest.fixture
def client(app):
    with TestClient(app.app, base_url="http://localhost") as c:
        yield c


def upload(client, path, **data):
    with path.open("rb") as f:
        return client.post("/api/runs/pdf", files={"file": ("Quiet Pumps.pdf", f, "application/pdf")}, data=data)


@pytest.fixture
def waiting(client, app, tmp_path):
    """A run that has read its PDF and waits for the user."""
    path = make_pdf(tmp_path / "pumps.pdf", ABOUT, PROFIT, BALANCE, CASH)
    app.scripts.append([read_answer()])
    reply = upload(client, path, asking_price=777.25, price_currency="INR")
    assert reply.status_code == 201, reply.text
    return wait(client, reply.json()["run_id"])


def test_pdf_run_from_upload_to_memo(client, app, waiting):
    run_id = waiting["run_id"]
    assert waiting["state"] == "needs_confirmation" and waiting["financials"] is None
    read = waiting["extraction"]["draft"]
    assert (read["figures"]["ebit"], read["figures"]["total_debt"], read["figures"]["cash"]) == (6600, 3250, 2000)
    assert waiting["extraction"]["price_mentions"] == ["Asking price: INR 777.25 crore for all the shares"]
    assert client.get("/api/runs").json()[0]["company_name"] == "Quiet Pumps.pdf"
    assert client.post(f"/api/runs/{run_id}/retry").status_code == 409
    assert client.get(f"/api/runs/{run_id}/document").content.startswith(b"%PDF-")

    checked = client.post(f"/api/runs/{run_id}/check", json=read).json()
    assert checked["errors"] == [] and checked["financials"]["ebitda"] == pytest.approx(81)
    wrong = {**read, "figures": {**read["figures"], "revenue": None}}
    assert client.post(f"/api/runs/{run_id}/confirm", json={"draft": wrong}).status_code == 422
    assert client.get(f"/api/runs/{run_id}").json()["state"] == "needs_confirmation"

    app.scripts.append([ideas(*PEERS), RISK, memo_answer(summary="Quiet Pumps Private Limited makes pumps.")])
    body = {"draft": read, "asking_price": 777.25, "price_currency": "INR"}
    assert client.post(f"/api/runs/{run_id}/confirm", json=body).status_code == 202
    run = wait(client, run_id)
    assert run["state"] == "complete", run["status"]
    assert run["financials"]["confirmed"] and run["financials"]["is_private"] and run["deal"]["mode"] == "pdf"
    assert run["deal"]["asking_price_equity"] == 777.25 and run["verdict"]["price_gap_pct"] is not None
    assert run["risks"]["qual_flags"][0]["verified"] and run["risks"]["qual_flags"][0]["source"] == "Company document, page 1"
    assert run["market_check"] is None and "777" in run["memo"]

    # The rule the design cares about most: nothing before the memo sees the price.
    calls = [text for llm in app.llms for _, text in llm.calls]
    assert len(calls) == 4 and not any("777" in text for text in calls[:-1])


def test_figures_can_be_changed_after_the_run(client, app, waiting):
    run_id, read = waiting["run_id"], waiting["extraction"]["draft"]
    script = [ideas(*PEERS), RISK, memo_answer(summary="It makes pumps.")]
    app.scripts += [script, script]
    client.post(f"/api/runs/{run_id}/confirm", json={"draft": read})
    first = wait(client, run_id)
    read["figures"]["ebit"] = 9000
    assert client.post(f"/api/runs/{run_id}/confirm", json={"draft": read}).status_code == 202
    second = wait(client, run_id)
    assert second["state"] == "complete" and second["extraction"]["draft"]["figures"]["ebit"] == 9000
    assert second["valuation"]["blended"]["mid"] > first["valuation"]["blended"]["mid"]


def test_failed_reading_can_be_tried_again(client, app, tmp_path):
    app.scripts += [["bad", "still bad"], [read_answer()]]
    run_id = upload(client, make_pdf(tmp_path / "p.pdf", ABOUT, PROFIT, BALANCE, CASH)).json()["run_id"]
    assert wait(client, run_id)["state"] == "failed"
    assert client.post(f"/api/runs/{run_id}/retry").status_code == 202
    assert wait(client, run_id)["state"] == "needs_confirmation"


def test_bad_uploads_are_refused(client, app, tmp_path):
    fake = tmp_path / "x.pdf"
    fake.write_bytes(b"hello")
    assert upload(client, fake).status_code == 415
    good = make_pdf(tmp_path / "p.pdf", ABOUT)
    assert upload(client, good, asking_price=-5).status_code == 422
    with good.open("rb") as f:
        evil = client.post("/api/runs/pdf", files={"file": f}, headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403 and app.llms == []
    assert ReadFigure.model_validate(fig("revenue", "Revenue", 1, "1")).prior is None


def test_one_quote_counts_as_one_risk():
    flag = json.loads(risk_answer(category="customers", summary="One big customer", quote="The largest customer accounted for 41%", source_id="P1"))["flags"][0]
    answer = RiskIdeas.model_validate({"flags": [flag, {**flag, "summary": "Losing it would hurt", "quote": flag["quote"] + "."}]})
    flags, _ = check_answer(answer, {"P1": ABOUT}, {"P1": "x"}, "Quiet Pumps")
    assert [f.summary for f in flags] == ["One big customer"]


def test_private_company_without_a_pdf(client, app):
    run_id = client.post("/api/runs/typed", json={}).json()["run_id"]
    waiting = client.get(f"/api/runs/{run_id}").json()
    assert waiting["state"] == "needs_confirmation" and waiting["request"]["typed"]
    draft = {
        **waiting["extraction"]["draft"], "company_name": "Corner Pumps", "business_summary": "Makes pumps.", "period_end": "2026-03-31",
        "figures": {"revenue": 60},
    }  # fmt: skip
    app.scripts.append([ideas(*PEERS), memo_answer(summary="Corner Pumps makes pumps.")])
    assert client.post(f"/api/runs/{run_id}/confirm", json={"draft": draft}).status_code == 202
    run = wait(client, run_id)
    assert run["state"] == "complete", run["status"]
    assert run["valuation"]["comps"]["multiple_used"] == "ev_revenue" and run["valuation"]["confidence"] == "Low"
    assert client.get(f"/api/runs/{run_id}/document").status_code == 404


def test_a_pound_pdf_is_valued_in_dollars(client, app, tmp_path):
    path = make_pdf(tmp_path / "pumps.pdf", ABOUT, PROFIT, BALANCE, CASH)
    app.scripts.append([read_answer(currency="gbp", country="GB", unit="thousand")])
    run_id = upload(client, path).json()["run_id"]
    read = wait(client, run_id)["extraction"]["draft"]
    assert read["currency"] == "GBP" and read["figures"]["revenue"] == 50000  # still as printed
    app.scripts.append([ideas(*PEERS), RISK, memo_answer(summary="It makes pumps.")])
    body = {"draft": read, "asking_price": 10, "price_currency": "GBP"}
    assert client.post(f"/api/runs/{run_id}/confirm", json=body).status_code == 202
    run = wait(client, run_id)
    pound = rate("GBP", "USD")
    assert run["state"] == "complete", run["status"]
    assert run["deal"]["currency"] == "USD" and run["deal"]["asking_price_equity"] == pytest.approx(10 * pound)
    assert run["financials"]["revenue"] == pytest.approx(5000 * pound)  # the page says lakhs, which beats the AI
