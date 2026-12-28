"""Stage 1 for PDFs: the LLM copies figures, Python finds each one on its page and works out the rest.
Stage 2 for PDFs: nothing goes on until a person has confirmed the figures."""

import json
import re
from collections.abc import Callable
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path

from deallens.data.errors import MarketDataError
from deallens.data.pdf import NUMBER, Page, clean, in_batches, pick_pages, printed_unit
from deallens.engine.validate import ValidationResult, validate
from deallens.llm.base import LLMProvider, ask, load_prompt
from deallens.schemas import (
    LEASES_OUT,
    UNIT_SIZES,
    Financials,
    PdfDraft,
    PdfFigures,
    ReadAnswer,
    ReadFigure,
    Source,
    ValidationSettings,
)
from deallens.stages.extract import UNITS, unit_for

ADDED_UP = {"depreciation", "cash", "debt", "capex"}
PART_OF = {
    "cash_equivalents": "cash", "bank_balances": "cash", "short_term_investments": "cash",
    "borrowings": "debt", "lease_liabilities": "debt",
}  # fmt: skip
WITH_PRIOR = {"revenue", "other_income", "operating_income", "ebitda", "finance_costs", "depreciation", "profit_before_exceptional", "profit_before_tax"}
# Balance sheet rows that are easy to miss.
EASY_TO_MISS = re.compile(
    r"^\W*(?:\(?\w{1,4}[).]\s*)*(?:other )?(?:bank balances|short-term investments|current investments|marketable securities|borrowings|lease liabilit|"
    r"long-term (?:debt|borrowings)|short-term (?:debt|borrowings)|current portion of|bank loans|bank overdrafts|notes payable|commercial paper|operating lease liabilit)", re.I
)  # fmt: skip
CELL = re.compile(r"(?<!\S)[$₹`£€]?\s*(?:\(?\d[\d,]*(?:\.\d+)?\)?|[-–—])(?!\S)")
# Which statement to trust when a figure is in several. Cash flow has all depreciation, the P&L only part of it.
BEST_KIND = {
    "depreciation": ("cf", "pl"), "capex": ("cf",), "operating_cash_flow": ("cf",),
    "debt": ("bs",), "cash": ("bs", "cf"), "minority_interest": ("bs",),
}  # fmt: skip
NAMES = {
    "revenue": "Revenue", "gross_profit": "Gross profit", "operating_income": "Operating profit", "ebitda": "EBITDA",
    "other_income": "Other income", "finance_costs": "Finance costs", "depreciation": "Depreciation",
    "profit_before_exceptional": "Profit before exceptional items", "profit_before_tax": "Profit before tax", "tax": "Tax",
    "net_income": "Net profit", "cash": "Cash", "debt": "Debt", "minority_interest": "Minority interest",
    "operating_cash_flow": "Operating cash flow", "capex": "CapEx",
}  # fmt: skip


def amount(printed: str | None) -> float | None:
    """"(1,234.5)" is -1234.5 and a dash is zero."""
    text = (printed or "").strip()
    if not text:
        return None
    if re.fullmatch(r"[\s$₹`£€]*[-–—−]+|nil", text, re.I):
        return 0.0
    found = NUMBER.findall(text)
    if len(found) != 1:
        return None
    negative = "(" in text or re.match(r"\s*[$₹`£€]?\s*[-–−]", text)
    return float(found[0].replace(",", "")) * (-1 if negative else 1)


def as_date(text: str | None) -> date | None:
    try:
        return date.fromisoformat((text or "").strip())
    except ValueError:
        return None


def find_row(figure: ReadFigure, text: str) -> str | None:
    """The line that holds the number, chosen by its label when several do."""
    wanted = NUMBER.findall(figure.current or "")
    if len(wanted) != 1:
        return None
    lines, label = clean(text).splitlines(), figure.label.casefold()
    rows = []
    for i, line in enumerate(lines):
        if wanted[0].replace(",", "") in {n.replace(",", "") for n in NUMBER.findall(line)}:
            # A long label can start on the line above.
            words = re.search(r"[A-Za-z]{3}", line)
            rows.append(line if words or i == 0 else f"{lines[i - 1]} {line}")
    return max(rows, key=lambda r: SequenceMatcher(None, label, r.casefold()[: len(label) + 10]).ratio(), default=None)


def consolidated_cells(row: str, page_text: str, current: str) -> tuple[str, str] | None:
    """On a page with standalone and consolidated columns side by side, the consolidated pair
    when current came from the standalone half. None when nothing has to change."""
    order = [m[0].casefold()[:4] for m in re.finditer(r"stand ?-?alone|consolidated", page_text[:1500], re.I)]
    if "cons" not in order or "stan" not in order:
        return None
    cells = [c.strip() for c in CELL.findall(row)]
    half, wanted = len(cells) // 2, NUMBER.findall(current)[0].replace(",", "")
    if len(cells) < 4 or len(cells) % 2:
        return None
    halves = cells[:half], cells[half:]
    mine, other = halves if order.index("cons") < order.index("stan") else halves[::-1]

    def place(side: list[str]) -> int | None:
        return next((i for i, c in enumerate(side) if [n.replace(",", "") for n in NUMBER.findall(c)] == [wanted]), None)

    if place(mine) is not None or (at := place(other)) is None:
        return None
    return mine[at], mine[at + 1] if at + 1 < half else ""


def current_investments(table: list[str]) -> list[str]:
    """Rows called just "Investments" are close to cash only under current assets."""
    current, rows = False, []
    for line in table:
        if re.search(r"total\W+(?:current )?assets|non-? ?current assets", line, re.I):
            current = False
        elif re.search(r"\bcurrent assets", line, re.I):
            current = True
        elif current and re.match(r"\W*(?:\(?\w{1,4}[).]\s*)*investments\b", line, re.I):
            rows.append(line)
    return rows


def is_asset(row: str, page_text: str) -> bool:
    """Loans the company gave to others are listed before the liabilities start."""
    lines = clean(page_text).splitlines()
    # The last one, because the top of the page is given twice.
    total = max((i for i, line in enumerate(lines) if re.match(r"\W*(?:[A-Z]\W+)?total\W+assets", line, re.I)), default=None)
    if total is None:
        return False
    places = [i for i, line in enumerate(lines) if line and line in row]
    return bool(places) and max(places) < total


def before_exceptional(answers: list[tuple[ReadAnswer, list[Page]]]) -> ReadFigure | None:
    """Profit before exceptional items, when the page has it and the LLM left it out."""
    figures = [(f, pages) for a, pages in answers for f in a.figures]
    if any(f.field in ("profit_before_exceptional", "operating_income") and f.current for f, _ in figures):
        return None
    for f, pages in figures:
        if f.field != "profit_before_tax" or not amount(f.current):
            continue
        for page in pages:
            row = find_row(f, page.text)
            other = next((x for x in page.text.splitlines() if re.search(r"before (?:tax and )?exceptional", x, re.I) and len(CELL.findall(x)) > 1), None)
            if not row or not other:
                continue
            cells, theirs = [c.strip() for c in CELL.findall(row)], [c.strip() for c in CELL.findall(other)]
            wanted = NUMBER.findall(f.current)
            at = next((i for i in range(1, len(cells) + 1) if NUMBER.findall(cells[-i]) == wanted), None)
            # The same column, counted from the right, because note numbers come first.
            if at and at <= len(theirs):
                prior = theirs[-at + 1] if at > 1 else None
                return ReadFigure(field="profit_before_exceptional", label=other[:80], page=page.number, current=theirs[-at], prior=prior)
    return None


def signed(field: str, row: str, value: float | None) -> float | None:
    if value is None:
        return None
    if field in ("depreciation", "capex", "debt", "cash"):
        return abs(value)
    if field == "other_income" and re.search(r"\(income\)\s*/?\s*expense|^\W*other expense", row, re.I):
        return -value  # "Other (income) expense": income is in brackets
    if field == "finance_costs" and re.search(r"interest income", row, re.I):
        return None  # interest earned, not paid
    if field == "finance_costs" and not re.search(r"income", row, re.I):
        return abs(value)
    return value


def add_up(answers: list[tuple[ReadAnswer, list[Page]]]) -> tuple[dict[str, tuple], list[Source], list[str]]:
    """Checks every figure against its page. Returns {field: (current, prior)}, sources and warnings."""
    rows: dict[str, dict[str, list]] = {}
    warnings = []
    for answer, pages in answers:
        for f in answer.figures:
            if amount(f.current) is None:
                continue
            on_page = [p for p in pages if p.number == f.page] or pages
            page, row = next(((p, r) for p in [*on_page, *pages] if (r := find_row(f, p.text))), (None, None))
            if row is None:
                if amount(f.current):
                    warnings.append(f"{NAMES[PART_OF.get(f.field, f.field)]}: the AI read {f.current}, but that isn't in the PDF, so it wasn't used")
                continue
            if f.field == "borrowings" and is_asset(row, page.text):
                continue
            field, current, prior = PART_OF.get(f.field, f.field), f.current, f.prior
            if fixed := consolidated_cells(row, page.text, current):
                current, prior = fixed
            numbers = {n.replace(",", "") for n in NUMBER.findall(row)}
            if amount(prior) and not {n.replace(",", "") for n in NUMBER.findall(prior)} <= numbers:
                if field in WITH_PRIOR:
                    warnings.append(f"{NAMES[field]}: last year's {prior} isn't in the same row, so it wasn't used")
                prior = None
            entry = (signed(field, row, amount(current)), signed(field, row, amount(prior)), page.number, row)
            found = rows.setdefault(field, {}).setdefault(page.kind, [])
            if entry[0] is not None and entry not in found:
                found.append(entry)

    values, sources = {}, []
    for field, by_kind in rows.items():
        wanted = (*BEST_KIND.get(field, ("pl",)), "pl", "bs", "cf", "other", "intro")
        order = [kind for k in wanted for kind, found in by_kind.items() if found and k in kind.split("+")]
        if not order:
            continue
        used = by_kind[order[0]] if field in ADDED_UP else by_kind[order[0]][:1]
        priors = [e[1] for e in used if e[1] is not None]
        values[field] = (sum(e[0] for e in used), sum(priors) if priors else None)
        if field == "debt" and (leases := [e[0] for e in used if "lease" in e[3].lower()]):
            values["lease_debt"] = (sum(leases), None)
        sources += [Source(field=field, page=e[2], text=e[3][:300]) for e in used]

    used_rows = {s.text for s in sources}
    for page in {p.number: p for _, pages in answers for p in pages if "bs" in p.kind.split("+")}.values():
        table = page.text.split("Page text:\n")[-1].splitlines()
        missed = [r for r in table if (EASY_TO_MISS.search(r) or r in current_investments(table)) and any(amount(c) for c in CELL.findall(r)[-2:]) and r[:300] not in used_rows]
        warnings += [f'Not counted as cash or debt: "{r[:120]}" on page {page.number}. Add it if it belongs' for r in missed[:4]]
    return values, sources, warnings


def operating_profit(values: dict[str, tuple], year: int) -> float | None:
    """The printed figure, or profit before tax with finance costs added back and other income taken off."""

    def get(field: str) -> float | None:
        return values.get(field, (None, None))[year]

    if get("operating_income") is not None:
        return get("operating_income")
    before_tax = get("profit_before_exceptional")
    if before_tax is None:
        before_tax = get("profit_before_tax")
    return None if before_tax is None else before_tax + (get("finance_costs") or 0) - (get("other_income") or 0)


def to_figures(values: dict[str, tuple]) -> PdfFigures:
    def now(field: str) -> float | None:
        return values.get(field, (None, None))[0]

    def before(field: str) -> float | None:
        return values.get(field, (None, None))[1]

    tax = now("tax")
    if tax is None and None not in (now("profit_before_tax"), now("net_income")):
        tax = now("profit_before_tax") - now("net_income")
    elif tax is not None and tax < 0 and None not in (now("profit_before_tax"), now("net_income")):
        # British accounts print tax as a cost, in brackets. A real tax credit makes the profit larger instead.
        if abs(now("profit_before_tax") + tax - now("net_income")) <= 0.01 * abs(tax):
            tax = -tax
    # Net interest income is printed as a negative cost. It counts for EBIT, but it isn't an expense.
    interest = now("finance_costs")
    figures = {
        "revenue": now("revenue"), "revenue_prior": before("revenue"), "gross_profit": now("gross_profit"),
        "ebit": operating_profit(values, 0), "ebit_prior": operating_profit(values, 1),
        "da": now("depreciation"), "da_prior": before("depreciation"),
        "printed_ebitda": now("ebitda"), "printed_ebitda_prior": before("ebitda"),
        "interest_expense": interest if interest is not None and interest >= 0 else None,
        "profit_before_tax": now("profit_before_tax"), "tax": tax, "net_income": now("net_income"),
        "operating_cash_flow": now("operating_cash_flow"), "capex": now("capex"),
        "total_debt": now("debt"), "lease_debt": now("lease_debt"), "cash": now("cash"), "minority_interest": now("minority_interest"),
    }  # fmt: skip
    return PdfFigures(**{k: None if v is None else round(v, 4) for k, v in figures.items()})


async def read_company(path: Path, pages: list[str], provider: LLMProvider) -> tuple[PdfDraft, list[Source], list[str]]:
    """pages must already be free of asking prices."""
    picked = pick_pages(path, pages)
    prompt, answers = load_prompt("extract"), []
    for batch in in_batches(picked, provider.document_chars):
        payload = json.dumps({"pages": [{"page": p.number, "text": p.text} for p in batch]}, ensure_ascii=False)
        answers.append((await ask(provider, prompt, payload, ReadAnswer), batch))

    if (missed := before_exceptional(answers)) is not None:
        next(a for a, pages in answers if any(p.number == missed.page for p in pages)).figures.append(missed)
    values, sources, warnings = add_up(answers)

    def first(name: str):
        return next((v for a, _ in answers if (v := getattr(a, name)) not in (None, "")), None)

    # The unit and date come from the part that held the revenue.
    main = next((a for a, _ in answers if any(f.field == "revenue" and f.current for f in a.figures)), answers[0][0])
    unit, currency = main.unit or first("unit"), main.currency or first("currency")
    seen = {u for p in picked if p.kind not in ("intro", "other") and (u := printed_unit(p.text))}
    if len(seen) == 1 and unit not in seen:
        unit = seen.pop()
    elif len(seen) > 1:
        warnings.append(f"The statements mention different units ({', '.join(sorted(seen))}). Check the unit")
    currency = (currency or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        currency = None
    if "revenue" not in values:
        warnings.append("No sales figure was found in the PDF. Small companies may leave out their profit and loss statement. Type the figures if you know them")
    if values.get("operating_income") is None and "profit_before_tax" in values:
        warnings.append("No operating profit is printed, so it is profit before tax plus finance costs minus other income")

    country = (first("country") or "").upper()
    draft = PdfDraft(
        company_name=first("company_name") or "",
        business_summary=first("business_summary") or "",
        country=country if re.fullmatch(r"[A-Z]{2}", country) else ("IN" if currency == "INR" else "US"),
        is_private=first("is_listed") is not True,
        currency=currency,
        unit=unit,
        period_end=as_date(main.period_end) or as_date(first("period_end")),
        figures=to_figures(values),
    )
    return draft, sources, warnings


def draft_financials(draft: PdfDraft, sources: list[Source], settings: ValidationSettings, get_rate: Callable[[str, str], float] | None = None) -> tuple[Financials | None, ValidationResult]:
    """The confirmed figures in the run's own unit, with everything that can be worked out from them."""
    missing = [
        text for value, text in (
            (draft.company_name.strip(), "Type the company's name"), (draft.business_summary.strip(), "Describe the business"),
            (draft.currency, "Choose the currency"), (draft.unit, "Choose the unit"), (draft.period_end, "Choose the end of the year"),
        ) if not value
    ]  # fmt: skip
    if missing:
        return None, ValidationResult(errors=missing)

    f = draft.figures
    # Interest rates and growth limits are only known for some currencies, so others become US dollars.
    currency, rate = (draft.currency if draft.currency in UNITS else "USD"), 1.0
    if currency != draft.currency:
        try:
            if get_rate is None:
                raise MarketDataError("no exchange rates")
            rate = get_rate(draft.currency, currency)
        except MarketDataError as e:
            return None, ValidationResult(errors=[f"{draft.currency} can't be converted to US dollars: {e}"])
    unit, size = unit_for(currency)
    factor = UNIT_SIZES[draft.unit] / size * rate

    def scaled(value: float | None) -> float | None:
        return None if value is None else value * factor

    def ebitda(ebit: float | None, da: float | None, printed: float | None) -> float | None:
        return ebit + da if ebit is not None and da is not None else printed

    ebit, da = f.ebit, f.da
    if ebit is None and da is not None and f.printed_ebitda is not None:
        ebit = f.printed_ebitda - da
    elif da is None and ebit is not None and f.printed_ebitda is not None:
        da = max(f.printed_ebitda - ebit, 0)
    before = f.profit_before_tax
    # US profit already has the rent taken out, so leases would be subtracted twice. Other countries' rules differ.
    leases_out = draft.country == "US" and bool(f.lease_debt) and f.total_debt is not None
    debt = max(f.total_debt - f.lease_debt, 0) if leases_out else f.total_debt
    fin = Financials(
        company_name=draft.company_name.strip(),
        business_summary=draft.business_summary.strip(),
        is_private=draft.is_private,
        country=draft.country,
        currency=currency,
        unit_scale=unit,
        period_type="FY",
        period_end=draft.period_end,
        revenue=scaled(f.revenue),
        revenue_prior=scaled(f.revenue_prior),
        gross_profit=scaled(f.gross_profit),
        ebitda=scaled(ebitda(ebit, da, f.printed_ebitda)),
        ebitda_prior=scaled(ebitda(f.ebit_prior, f.da_prior, f.printed_ebitda_prior)),
        ebit=scaled(ebit),
        da=scaled(da),
        interest_expense=scaled(f.interest_expense),
        tax_rate=f.tax / before if f.tax is not None and before is not None and before > 0 else None,
        net_income=scaled(f.net_income),
        capex=scaled(f.capex),
        fcf=scaled(f.operating_cash_flow - f.capex) if None not in (f.operating_cash_flow, f.capex) else None,
        total_debt=scaled(debt),
        cash=scaled(f.cash),
        minority_interest=scaled(f.minority_interest),
        sources=sources,
    )
    checks = validate(fin, settings)
    if f.printed_ebitda is not None and fin.ebitda is not None:
        printed = validate(fin.model_copy(update={"ebitda": scaled(f.printed_ebitda)}), settings)
        if any("differs" in w for w in printed.warnings):
            checks.warnings.append("The EBITDA printed in the PDF differs from EBIT + D&A, which is used here")
    fin.flags = checks.warnings + checks.flags + [LEASES_OUT] * leases_out
    if rate != 1:
        fin.flags.append(f"Converted from {draft.currency} to US dollars at the latest rate: 1 {draft.currency} = {rate:,.4g} USD")
    return fin, checks


