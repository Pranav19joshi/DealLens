"""Runs the stages in order and saves every result in runs/<run_id>/."""

import asyncio
import json
import re
import time
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from deallens.config import load_assumptions, load_market
from deallens.data.errors import MarketDataError
from deallens.data.pdf import read_pages, remove_prices
from deallens.engine.validate import validate
from deallens.engine.valuation import value_company, without_peers
from deallens.engine.verdict import decide
from deallens.llm.base import LLMProvider, load_prompt
from deallens.schemas import (
    Deal,
    Extraction,
    Financials,
    MarketCheck,
    Overrides,
    PdfDraft,
    PdfFigures,
    PdfPages,
    PeerSet,
    Risks,
    RunRequest,
    StageStatus,
    Status,
    Valuation,
    Verdict,
)
from deallens.stages.extract import financials_from_market, unit_for
from deallens.stages.memo import write_memo
from deallens.stages.peers import GetRate, MarketSource, find_peers
from deallens.stages.read_pdf import draft_financials, read_company
from deallens.stages.risk import GetFiling, GetNews, find_document_risks, find_risks

RUNS_DIR = Path(__file__).resolve().parent.parent / "runs"
# Each stage and the files it leaves behind.
STAGES = {
    "extract": ("deal.json", "financials.json", "market_check.json"),
    "validate": (),
    "peers": ("peers.json",),
    "risk": ("risks.json",),
    "valuation": ("valuation.json",),
    "verdict": ("verdict.json",),
    "memo": ("deal_memo.md",),
}
# A PDF run stops after reading, until the user has confirmed the figures.
PDF_STAGES = {**STAGES, "extract": ("pages.json", "extraction.json"), "validate": ("deal.json", "financials.json")}
PDF_FILE = "document.pdf"
PROMPTS = ("extract", "peers", "peers_check", "risk", "risk_document", "memo")

M = TypeVar("M", bound=BaseModel)


class NotConfirmed(ValueError):
    """The figures can't be confirmed yet. The message is shown to the user."""


class RunFailed(Exception):
    """A stage failed. The message is shown to the user."""


class Run:
    """One run's folder: result files, status.json and events.jsonl."""

    def __init__(self, folder: Path, status: Status) -> None:
        self.id = folder.name
        self.folder = folder
        self.status = status
        # Runs saved before a stage existed can still be continued.
        self.status.stages = {s: status.stages.get(s, StageStatus()) for s in STAGES}

    @classmethod
    def create(cls, request: RunRequest, runs_dir: Path = RUNS_DIR) -> "Run":
        name = request.ticker or ("PRIVATE" if request.typed else None) or Path(request.pdf_name or "PDF").stem.upper()[:30]
        safe = re.sub(r"[^A-Z0-9.\-]", "_", name).rstrip(".")
        run_id = f"{datetime.now():%Y%m%d-%H%M%S-%f}-{safe}"
        folder = runs_dir / run_id
        folder.mkdir(parents=True)
        run = cls(folder, Status(run_id=run_id, stages={}))
        run.save("request.json", request)
        run.save_status()
        return run

    @classmethod
    def open(cls, folder: Path) -> "Run":
        return cls(folder, Status.model_validate_json((folder / "status.json").read_text(encoding="utf-8")))

    def save(self, name: str, model: BaseModel) -> None:
        (self.folder / name).write_text(model.model_dump_json(indent=2), encoding="utf-8")

    def load(self, name: str, model: type[M]) -> M:
        return model.model_validate_json((self.folder / name).read_text(encoding="utf-8"))

    def has(self, name: str) -> bool:
        return (self.folder / name).exists()

    @property
    def from_pdf(self) -> bool:
        """Or from figures the user typed. Both are confirmed first and have no news."""
        return self.has(PDF_FILE) or self.has("extraction.json")

    @property
    def waiting(self) -> bool:
        """For the user to confirm the figures from a PDF."""
        return self.status.stages["validate"].state == "needs_confirmation"

    def request(self) -> RunRequest:
        if self.has("request.json"):
            return self.load("request.json", RunRequest)
        deal = self.load("deal.json", Deal)
        return RunRequest(ticker=deal.ticker, asking_price=deal.asking_price_equity)

    def save_status(self) -> None:
        self.save("status.json", self.status)

    def finished(self, stage: str) -> bool:
        return self.status.stages[stage].state == "done" and all(
            map(self.has, (PDF_STAGES if self.from_pdf else STAGES)[stage])
        )

    def fail(self, stage: str, error: str) -> None:
        self.status.stages[stage].state, self.status.stages[stage].error = "failed", error
        self.save_status()
        self.event("failed", stage=stage, error=error)

    def event(self, kind: str, **details) -> None:
        line = json.dumps({"time": datetime.now().isoformat(), "event": kind, **details})
        with (self.folder / "events.jsonl").open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    @contextmanager
    def stage(self, name: str, provider: LLMProvider):
        stage = self.status.stages[name] = StageStatus(state="running")
        self.save_status()
        self.event("stage_started", stage=name)
        started, tokens = time.monotonic(), provider.tokens

        def measure() -> None:
            stage.seconds = round(time.monotonic() - started, 2)
            stage.tokens = provider.tokens - tokens

        try:
            yield
        except Exception as e:
            measure()
            self.fail(name, str(e))
            raise RunFailed(f"{name} failed: {e}") from e
        measure()
        stage.state = "done"
        self.save_status()
        self.event("stage_done", stage=name, seconds=stage.seconds, tokens=stage.tokens)


def asking_price(request: RunRequest, currency: str, get_rate: GetRate) -> float | None:
    """The price in the run's own currency and unit. Infosys trades in INR but is valued in USD."""
    given = request.price_currency
    if request.asking_price is None or given in (None, currency):
        return request.asking_price
    return request.asking_price * unit_for(given)[1] * get_rate(given, currency) / unit_for(currency)[1]


def save_valuation(run: Run, valuation: Valuation) -> None:
    """The market comparison is only for people to read. Nothing in the pipeline uses it."""
    run.save("valuation.json", valuation)
    if not run.has("market_check.json"):
        return  # a PDF has no market price
    market_cap = run.load("market_check.json", MarketCheck).market_cap
    fair = valuation.blended.mid if valuation.blended else None
    run.save(
        "market_check.json",
        MarketCheck(
            market_cap=market_cap, fair_mid=fair, fair_vs_market_pct=None if fair is None else fair / market_cap - 1
        ),
    )


def judge(run: Run, valuation: Valuation) -> Verdict:
    settings = valuation.assumptions.settings
    price = run.load("deal.json", Deal).asking_price_equity
    tier = run.load("risks.json", Risks).risk_tier
    return decide(price, valuation, tier, settings.verdict, settings.peers.manual_review_below)


def revalue(run: Run, overrides: Overrides) -> tuple[Valuation, Verdict]:
    """Values a finished run again with the settings it was saved with. No LLM, and nothing is saved."""
    saved = run.load("valuation.json", Valuation)
    used = saved.assumptions
    if saved.ml_model:  # older runs were made without it
        used.settings.learned = load_assumptions().learned
    fin, peers = run.load("financials.json", Financials), run.load("peers.json", PeerSet)
    valuation = value_company(fin, peers, used.settings, used.market, overrides)
    return valuation, judge(run, valuation)


def recalculate(run: Run, overrides: Overrides) -> None:
    valuation, verdict = revalue(run, overrides)
    save_valuation(run, valuation)
    run.save("verdict.json", verdict)
    run.status.memo_stale = True
    run.save_status()


def whole_price(request: RunRequest) -> float | None:
    """The typed price in whole rupees, dollars or pounds."""
    return None if request.asking_price is None else request.asking_price * unit_for(request.price_currency or "USD")[1]


def start_typed(run: Run) -> None:
    """An empty form, waiting for the user's figures."""
    empty = PdfDraft(
        company_name="", business_summary="", country="IN", is_private=True, currency="INR", unit="crore",
        period_end=None, figures=PdfFigures(),
    )  # fmt: skip
    run.save("pages.json", PdfPages(pages=[]))
    run.save("extraction.json", Extraction(draft=empty, sources=[], warnings=[], price_mentions=[]))
    run.status.stages["extract"] = StageStatus(state="done")
    run.status.stages["validate"] = StageStatus(state="needs_confirmation")
    run.save_status()
    run.event("needs_confirmation", stage="validate")


async def read_document(run: Run, provider: LLMProvider) -> None:
    """Reads the PDF. Everything after this uses text without the asking price."""
    path = run.folder / PDF_FILE
    pages = await asyncio.to_thread(read_pages, path)
    pages, mentions = await asyncio.to_thread(remove_prices, pages, whole_price(run.request()))
    run.save("pages.json", PdfPages(pages=pages))
    draft, sources, warnings = await read_company(path, pages, provider)
    run.save("extraction.json", Extraction(draft=draft, sources=sources, warnings=warnings, price_mentions=mentions))


def confirm(run: Run, draft: PdfDraft, request: RunRequest, get_rate: GetRate) -> None:
    """Saves the figures the user approved. The next execute() goes on from here."""
    extraction = run.load("extraction.json", Extraction)
    fin, checks = draft_financials(draft, extraction.sources, load_assumptions().validation, get_rate)
    if fin is None or not checks.ok:
        raise NotConfirmed(". ".join(checks.errors))
    fin.confirmed = True
    deal = Deal(
        run_id=run.id, mode="pdf", company_name=fin.company_name,
        asking_price_equity=asking_price(request, fin.currency, get_rate), currency=fin.currency, unit_scale=fin.unit_scale,
    )  # fmt: skip
    # The price may have been typed just now, so the text for the risk step is cleaned again.
    pages, _ = remove_prices(run.load("pages.json", PdfPages).pages, whole_price(request))
    run.save("pages.json", PdfPages(pages=pages))
    run.save("request.json", request)
    run.save("extraction.json", extraction.model_copy(update={"draft": draft}))
    run.save("deal.json", deal)
    run.save("financials.json", fin)
    names = list(STAGES)
    for name in names[names.index("validate") + 1 :]:
        run.status.stages[name] = StageStatus()
    run.status.stages["validate"] = StageStatus(state="done")
    run.save_status()
    run.event("confirmed")


async def execute(
    run: Run,
    provider: LLMProvider,
    source: MarketSource,
    get_rate: GetRate,
    get_news: GetNews,
    get_filing: GetFiling | None = None,
) -> Valuation | None:
    """Runs every stage that isn't finished. Once one runs, all the later ones do too.
    Returns None when a PDF's figures still have to be confirmed."""
    assumptions = load_assumptions()
    request = run.request()
    run.status.provider, run.status.model = provider.name, provider.model
    run.status.prompt_version = sha256("".join(map(load_prompt, PROMPTS)).encode()).hexdigest()[:12]
    todo = list(STAGES)
    while todo and run.finished(todo[0]):
        todo.pop(0)
    for name in todo:
        run.status.stages[name] = StageStatus()
    run.save_status()

    if run.from_pdf and "validate" in todo:
        if "extract" in todo:
            with run.stage("extract", provider):
                await read_document(run, provider)
        run.status.stages["validate"] = StageStatus(state="needs_confirmation")
        run.save_status()
        run.event("needs_confirmation", stage="validate")
        return None

    if "extract" in todo:
        with run.stage("extract", provider):
            company = await asyncio.to_thread(source.fetch, request.ticker)
            if company.currency not in assumptions.dcf.terminal_growth:
                raise MarketDataError(f"companies reporting in {company.currency} aren't supported yet")
            unit, unit_size = unit_for(company.currency)
            deal = Deal(
                run_id=run.id, mode="ticker", company_name=company.name, ticker=request.ticker,
                asking_price_equity=await asyncio.to_thread(asking_price, request, company.currency, get_rate),
                currency=company.currency, unit_scale=unit,
            )  # fmt: skip
            rate = await asyncio.to_thread(get_rate, company.price_currency, company.currency)
            run.save("deal.json", deal)
            run.save("financials.json", financials_from_market(company))
            run.save(
                "market_check.json",
                MarketCheck(market_cap=company.market_cap * rate / unit_size, fair_mid=None, fair_vs_market_pct=None),
            )

    deal, fin = run.load("deal.json", Deal), run.load("financials.json", Financials)

    if "validate" in todo:
        with run.stage("validate", provider):
            checks = validate(fin, assumptions.validation)
            fin.flags = list(dict.fromkeys(fin.flags + checks.warnings + checks.flags))
            # Only PDF numbers need a person to confirm them.
            fin.confirmed = checks.ok
            run.save("financials.json", fin)
            if not checks.ok:
                raise ValueError("; ".join(checks.errors))

    if "peers" in todo:
        with run.stage("peers", provider):
            whole_revenue = fin.revenue * unit_for(fin.currency)[1]
            run.save("peers.json", await find_peers(fin, whole_revenue, provider, source, get_rate, assumptions))
    peers = run.load("peers.json", PeerSet)

    # After peers, not alongside them, because free plans limit tokens per minute.
    if "risk" in todo:
        with run.stage("risk", provider):
            if run.from_pdf:
                pages = run.load("pages.json", PdfPages).pages
                risks = await find_document_risks(fin, pages, provider, assumptions.risk)
            else:
                risks = await find_risks(fin, request.ticker, provider, get_news, assumptions.risk, get_filing)
            run.save("risks.json", risks)
    risks = run.load("risks.json", Risks)

    if "valuation" in todo:
        with run.stage("valuation", provider):
            save_valuation(run, value_company(fin, peers, assumptions, load_market(fin.currency)))
    valuation = run.load("valuation.json", Valuation)

    if "verdict" in todo:
        with run.stage("verdict", provider):
            run.save("verdict.json", judge(run, valuation))
    verdict = run.load("verdict.json", Verdict)

    if "memo" in todo:
        with run.stage("memo", provider):
            used = without_peers(peers, valuation.overrides.excluded_peers, valuation.assumptions.settings.peers)
            memo = await write_memo(deal, fin, used, valuation, risks, verdict, provider)
            (run.folder / "deal_memo.md").write_text(memo, encoding="utf-8")
            run.status.memo_stale = False

    run.event("complete")
    return valuation


async def run_ticker(
    ticker: str,
    provider: LLMProvider,
    source: MarketSource,
    get_rate: GetRate,
    get_news: GetNews,
    asking_price: float | None = None,
    runs_dir: Path = RUNS_DIR,
    get_filing: GetFiling | None = None,
) -> tuple[Path, Valuation]:
    run = Run.create(RunRequest(ticker=ticker.strip().upper(), asking_price=asking_price), runs_dir)
    return run.folder, await execute(run, provider, source, get_rate, get_news, get_filing)
