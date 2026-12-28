"""The web layer. It starts runs, streams progress and recalculates. The work happens in deallens/."""

import asyncio
import json
import re
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from deallens.data.errors import MarketDataError
from deallens.data.fx import get_rate
from deallens.data.market import YahooSource
from deallens.data.filings import fetch_filing
from deallens.data.news import fetch_news
from deallens.llm.base import LLMError, LLMProvider
from deallens.llm.providers import make_provider
from deallens.config import load_assumptions
from deallens.pipeline import (
    PDF_FILE,
    RUNS_DIR,
    STAGES,
    NotConfirmed,
    Run,
    RunFailed,
    confirm,
    execute,
    recalculate,
    revalue,
    start_typed,
)
from deallens.schemas import Currency, Deal, Extraction, Financials, Overrides, PdfDraft, RunRequest, StageStatus, Valuation, Verdict
from deallens.stages.read_pdf import draft_financials

FRONTEND = Path(__file__).resolve().parent.parent / "frontend" / "out"
LOCAL_HOSTS = ["127.0.0.1", "localhost"]
RESULT_FILES = ("extraction", "deal", "financials", "peers", "risks", "valuation", "verdict", "market_check")
POLL_SECONDS = 0.3
MAX_PDF_BYTES = 100 * 1024 * 1024

Execute = Callable[[Run, LLMProvider], "asyncio.Future"]


class Price(BaseModel):
    asking_price: float | None = Field(default=None, gt=0, le=1e12, allow_inf_nan=False)
    price_currency: Currency | None = None


class NewRun(Price):
    ticker: str = Field(pattern=r"^\s*[A-Za-z0-9][A-Za-z0-9.&\-]{0,19}\s*$")


class Confirmation(Price):
    draft: PdfDraft


async def execute_live(run: Run, provider: LLMProvider) -> None:
    # A new source for each run, so prices aren't kept for as long as the server is open.
    await execute(run, provider, YahooSource(), get_rate, fetch_news, fetch_filing)


def state_of(run: Run, active: bool) -> str:
    if active:
        return "running"
    if run.waiting:
        return "needs_confirmation"
    if any(s.state == "failed" for s in run.status.stages.values()):
        return "failed"
    return "complete" if all(map(run.finished, STAGES)) else "incomplete"


def create_app(
    runs_dir: Path = RUNS_DIR,
    get_provider: Callable[[], LLMProvider] = make_provider,
    work: Callable = execute_live,
    frontend: Path = FRONTEND,
    rates: Callable[[str, str], float] = get_rate,
) -> FastAPI:
    jobs: dict[str, asyncio.Task] = {}
    # One run at a time, because free AI plans limit tokens per minute.
    turn = asyncio.Semaphore(1)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        for folder in runs_dir.glob("*/status.json"):
            try:
                run = Run.open(folder.parent)
            except ValueError:
                continue
            for name, stage in run.status.stages.items():
                if stage.state == "running":
                    run.fail(name, "DealLens was closed during this step")
        yield
        for job in jobs.values():
            job.cancel()
        await asyncio.gather(*jobs.values(), return_exceptions=True)

    app = FastAPI(title="DealLens", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)

    @app.middleware("http")
    async def same_site_only(request: Request, call_next):
        """Other websites open in the browser can't start runs or spend tokens."""
        origin = request.headers.get("origin")
        if request.method not in ("GET", "HEAD") and origin and urlsplit(origin).hostname not in LOCAL_HOSTS:
            return JSONResponse({"detail": "Requests from other websites aren't allowed"}, 403)
        return await call_next(request)

    def active(run_id: str) -> bool:
        return run_id in jobs and not jobs[run_id].done()

    # The handlers are async so that files are never read while a run is writing them.
    def find(run_id: str) -> Run:
        folder = runs_dir / run_id
        if not re.fullmatch(r"[A-Za-z0-9_\-][A-Za-z0-9._\-]*", run_id) or not (folder / "status.json").is_file():
            raise HTTPException(404, "This run doesn't exist")
        try:
            return Run.open(folder)
        except ValueError as e:
            raise HTTPException(500, "This run's files can't be read") from e

    def idle(run_id: str) -> Run:
        run = find(run_id)
        if active(run_id):
            raise HTTPException(409, "This run is still working")
        return run

    def provider() -> LLMProvider:
        try:
            return get_provider()
        except LLMError as e:
            raise HTTPException(400, str(e)) from e

    def launch(run: Run, llm: LLMProvider) -> None:
        async def job() -> None:
            async with turn:
                try:
                    await work(run, llm)
                except RunFailed:
                    pass  # already saved in the run
                except Exception as e:
                    # A bug outside any stage must still end the run on screen.
                    stage = next((n for n in STAGES if not run.finished(n)), "memo")
                    run.fail(stage, f"Unexpected error: {e}")

        jobs[run.id] = asyncio.create_task(job())

    @app.get("/api/config")
    async def config():
        try:
            llm = get_provider()
        except LLMError as e:
            return {"ready": False, "problem": str(e)}
        return {"ready": True, "provider": llm.name, "model": llm.model}

    @app.post("/api/runs", status_code=201)
    async def start(new: NewRun):
        llm = provider()
        request = RunRequest(**{**new.model_dump(), "ticker": new.ticker.strip().upper()})
        run = Run.create(request, runs_dir)
        launch(run, llm)
        return {"run_id": run.id}

    @app.post("/api/runs/pdf", status_code=201)
    async def start_pdf(
        file: UploadFile = File(),
        asking_price: float | None = Form(default=None, gt=0, le=1e12, allow_inf_nan=False),
        price_currency: Literal["INR", "USD"] | None = Form(default=None),
    ):
        if (file.size or 0) > MAX_PDF_BYTES:
            raise HTTPException(413, "This PDF is over 100 MB")
        content = await file.read()
        # Some PDFs have a few stray bytes before the header.
        if b"%PDF-" not in content[:1024]:
            raise HTTPException(415, "This file isn't a PDF")
        llm = provider()
        name = re.split(r"[\\/]", file.filename or "")[-1][:100] or "document.pdf"
        run = Run.create(
            RunRequest(pdf_name=name, asking_price=asking_price, price_currency=price_currency), runs_dir
        )
        (run.folder / PDF_FILE).write_bytes(content)
        launch(run, llm)
        return {"run_id": run.id}

    @app.post("/api/runs/typed", status_code=201)
    async def start_without_pdf():
        """A form for a private company with no PDF. Nothing runs until it is confirmed."""
        run = Run.create(RunRequest(typed=True), runs_dir)
        start_typed(run)
        return {"run_id": run.id}

    @app.get("/api/runs/{run_id}/document")
    async def document(run_id: str):
        run = find(run_id)
        if not run.has(PDF_FILE):
            raise HTTPException(404, "This run has no PDF")
        return FileResponse(run.folder / PDF_FILE, media_type="application/pdf", content_disposition_type="inline")

    def extracted(run: Run) -> Run:
        if not run.from_pdf or not run.has("extraction.json"):
            raise HTTPException(409, "This run has no figures to confirm")
        return run

    @app.post("/api/runs/{run_id}/check")
    async def check(run_id: str, draft: PdfDraft):
        """What the typed figures lead to. Saves nothing."""
        run = extracted(find(run_id))
        sources = run.load("extraction.json", Extraction).sources
        fin, checks = await asyncio.to_thread(draft_financials, draft, sources, load_assumptions().validation, rates)
        return {"financials": fin, "errors": checks.errors, "warnings": checks.warnings}

    @app.post("/api/runs/{run_id}/confirm", status_code=202)
    async def confirm_figures(run_id: str, body: Confirmation):
        run = extracted(idle(run_id))
        llm = provider()
        price = body.model_dump(include={"asking_price", "price_currency"})
        try:
            confirm(run, body.draft, run.request().model_copy(update=price), rates)
        except NotConfirmed as e:
            raise HTTPException(422, str(e)) from e
        except MarketDataError as e:
            raise HTTPException(502, f"The price can't be converted: {e}") from e
        launch(run, llm)
        return {"run_id": run.id}

    @app.get("/api/runs")
    async def list_runs():
        rows = []
        for folder in sorted((p.parent for p in runs_dir.glob("*/status.json")), reverse=True):
            try:
                run = Run.open(folder)
                deal = run.load("deal.json", Deal) if run.has("deal.json") else None
                valuation = run.load("valuation.json", Valuation) if run.has("valuation.json") else None
                verdict = run.load("verdict.json", Verdict) if run.has("verdict.json") else None
                request = run.request()
            except (ValueError, OSError):
                continue  # one broken folder shouldn't hide the rest
            rows.append(
                {
                    "run_id": run.id,
                    "ticker": request.ticker,
                    "company_name": deal.company_name if deal else request.pdf_name or "Private company",
                    "state": state_of(run, active(run.id)),
                    "verdict": verdict.verdict if verdict else None,
                    "fair_mid": valuation.blended.mid if valuation and valuation.blended else None,
                    "currency": deal.currency if deal else None,
                    "unit_scale": deal.unit_scale if deal else None,
                }
            )
        return rows

    @app.get("/api/runs/{run_id}")
    async def get_run(run_id: str):
        run = find(run_id)
        result = {
            name: json.loads((run.folder / f"{name}.json").read_text(encoding="utf-8"))
            if run.has(f"{name}.json")
            else None
            for name in RESULT_FILES
        }
        base = None
        if all(result[name] for name in ("valuation", "peers", "risks")):
            # What the sliders go back to.
            valuation, _ = revalue(run, Overrides())
            fin = run.load("financials.json", Financials)
            base = {
                "blended": valuation.blended,
                "growth": valuation.dcf.years[0].growth if valuation.dcf else None,
                "discount_rate": valuation.dcf.wacc.wacc if valuation.dcf else None,
                "terminal_growth": valuation.dcf.terminal_growth if valuation.dcf else None,
                "ebit_margin": fin.ebit / fin.revenue if fin.ebit is not None else None,
                "risk_free": valuation.assumptions.market.risk_free,
            }
        return {
            "run_id": run.id,
            "state": state_of(run, active(run_id)),
            "request": run.request(),
            "status": run.status,
            "memo": (run.folder / "deal_memo.md").read_text(encoding="utf-8") if run.has("deal_memo.md") else None,
            "base": base,
            **result,
        }

    @app.get("/api/runs/{run_id}/events")
    async def events(run_id: str, last_event_id: int = Header(default=0, ge=0)):
        path = find(run_id).folder / "events.jsonl"

        async def stream():
            sent = last_event_id
            while True:
                # Checked before reading, so the last events can't be missed.
                working = active(run_id)
                lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
                for number, line in enumerate(lines[sent:], start=sent + 1):
                    yield f"id: {number}\ndata: {line}\n\n"
                sent = max(sent, len(lines))
                if not working:
                    yield "event: end\ndata: {}\n\n"
                    return
                await asyncio.sleep(POLL_SECONDS)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.post("/api/runs/{run_id}/retry", status_code=202)
    async def retry(run_id: str):
        run = idle(run_id)
        if state_of(run, False) == "complete":
            raise HTTPException(409, "This run is already finished")
        if run.waiting:
            raise HTTPException(409, "Confirm the figures first")
        launch(run, provider())
        return {"run_id": run.id}

    def valued(run: Run) -> Run:
        if not all(map(run.has, ("valuation.json", "peers.json", "risks.json", "verdict.json"))):
            raise HTTPException(409, "This run has no finished valuation yet")
        return run

    @app.post("/api/runs/{run_id}/preview")
    async def preview(run_id: str, overrides: Overrides):
        valuation, verdict = revalue(valued(find(run_id)), overrides)
        return {"valuation": valuation, "verdict": verdict}

    @app.post("/api/runs/{run_id}/recalculate")
    async def save_changes(run_id: str, overrides: Overrides):
        recalculate(valued(idle(run_id)), overrides)
        return {"run_id": run_id}

    @app.post("/api/runs/{run_id}/memo", status_code=202)
    async def rewrite_memo(run_id: str):
        run = valued(idle(run_id))
        llm = provider()
        run.status.stages["memo"] = StageStatus()
        run.save_status()
        launch(run, llm)
        return {"run_id": run.id}

    @app.api_route("/api/{path:path}", methods=["GET", "POST"], include_in_schema=False)
    async def unknown(path: str):
        raise HTTPException(404, "Not found")

    if frontend.is_dir():
        app.mount("/", StaticFiles(directory=frontend, html=True))
    else:

        @app.get("/")
        async def not_built():
            return HTMLResponse("The website isn't built yet. Run <code>npm run build</code> in frontend.", 503)

    return app
