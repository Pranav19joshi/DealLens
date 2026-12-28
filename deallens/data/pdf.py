"""Reads PDFs. Finds the pages worth sending to the LLM and removes any asking price from them."""

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader

from deallens.data.errors import MarketDataError
from deallens.schemas import UNIT_SIZES

MAX_PAGES = 1000
MIN_TEXT = 200  # characters in the whole file; less means it is a scan
HEADING_LINES, HEADING_CHARS = 12, 900
INTRO_CHARS = 1500

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


class PdfError(MarketDataError):
    """The PDF can't be used. Shown to the user."""


@dataclass
class Page:
    number: int
    kind: str  # intro, other, or the statements on it, such as pl or pl+bs
    text: str


def clean(text: str) -> str:
    # NFKC turns the single character "ﬁ" into "fi", so words can be searched.
    lines = (" ".join(line.split()) for line in unicodedata.normalize("NFKC", text).splitlines())
    return "\n".join(line for line in lines if line)


def read_pages(path: Path) -> list[str]:
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise PdfError("this PDF needs a password. Save a copy without one and try again")
        if len(reader.pages) > MAX_PAGES:
            raise PdfError(f"this PDF has over {MAX_PAGES} pages")
        pages = []
        for page in reader.pages:
            try:
                pages.append(clean(page.extract_text()))
            except Exception:  # one damaged page shouldn't stop the rest
                pages.append("")
    except PdfError:
        raise
    except Exception as e:  # pypdf raises many kinds of error on damaged files
        raise PdfError(f"this PDF can't be opened ({e})") from e
    if sum(map(len, pages)) < MIN_TEXT:
        raise PdfError("this PDF has no readable text. It may be a scan or a picture")
    return pages


def column_headings(path: Path, number: int) -> str:
    """The top of a page as it looks. Plain text can put the column headings after the table."""
    try:
        text = clean(PdfReader(path).pages[number - 1].extract_text(extraction_mode="layout"))
    except Exception:  # a bonus; the plain text is still there
        return ""
    return "\n".join(text.splitlines()[:HEADING_LINES])[:HEADING_CHARS]


# --- which pages matter ------------------------------------------------------

STATEMENTS = {
    "pl": (
        r"statements? of (?:consolidated )?(?:profit (?:and|&) loss|operations|income|earnings)|income statement|profit and loss account|financial results",
        (
            r"revenue|turnover|net sales|\bsales\b", r"other income|other \(income\)", r"cost of|expenses?\b", r"before (?:income )?tax",
            r"\btax\b", r"net income|profit for the|profit after tax", r"per (?:equity |common )?share|\beps\b|basic",
        ),
    ),
    "bs": (
        r"balance sheets?|statement of (?:financial position|assets and liabilities)",
        (
            r"total\W+assets", r"payables?|creditors", r"receivables?|debtors", r"inventor|goodwill|intangible", r"borrowings|debt|lease liabilit",
            r"cash (?:and|at)", r"total\W+(?:shareholders|stockholders|equity|liabilities)",
        ),
    ),
    "cf": (
        r"statements? of (?:consolidated )?cash flows?|cash flow statement",
        (
            r"operating activities|operations", r"investing activities", r"financing activities", r"depreciation",
            r"property|capital expenditure", r"dividends?", r"(?:increase|decrease).{0,40}cash|cash.{0,40}(?:beginning|end)",
        ),
    ),
}  # fmt: skip
MIN_MARKERS = 4


def numeric_lines(text: str) -> list[str]:
    """Table rows: lines with words and at least one amount."""
    return [
        line for line in text.splitlines()
        if re.search(r"[A-Za-z]{3}", line) and re.search(r"\d[\d,.]*\d(?=\W*(?:[\d(—–-]|$))", line)
    ]  # fmt: skip


def score(text: str, kind: str) -> tuple[int, float]:
    """How many typical rows the page has, and an overall score."""
    title, markers = STATEMENTS[kind]
    rows = numeric_lines(text)
    if not rows:
        return 0, 0
    joined = "\n".join(rows)
    found = sum(bool(re.search(m, joined, re.I)) for m in markers)
    total = found + 3 * len(rows) / len(text.splitlines())
    # A page of notes or commentary mentions the title in a sentence, not on a line of its own.
    for line in text.splitlines():
        if len(line) < 120 and (m := re.search(title, line, re.I)):
            total += 2
            if "consolidated" in line.casefold() and not re.search(r"notes to", line, re.I):
                total += 2
            elif m.start() > 40:
                total -= 1
            break
    # Column titles can say it instead. Long runs of commentary are less likely to be the statement.
    total += 1 if re.search(r"^\W*consolidated\W*$|stand ?-?alone consolidated", text, re.I | re.M) else 0
    return found, total - len(text) / 5000


def find_statements(pages: list[str]) -> dict[str, list[int]]:
    """Page numbers of each statement, starting at 1."""
    result = {}
    for kind in STATEMENTS:
        scores = [score(text, kind) for text in pages]
        good = [i for i, (found, _) in enumerate(scores) if found >= MIN_MARKERS]
        if not good:
            continue
        best = max(good, key=lambda i: scores[i][1])
        chosen = [best]
        # A long statement goes on to the next page.
        if best + 1 < len(pages) and re.search(r"cont(?:inue)?d", pages[best + 1][:400], re.I) and scores[best + 1][0] >= 2:
            chosen.append(best + 1)
        result[kind] = [i + 1 for i in chosen]
    return result


ABOUT = re.compile(
    r"corporate information|general information|company overview|about (?:us|the company)|nature of (?:operations|business)|"
    r"description of business|principal (?:business )?activit|\bis engaged in\b|item 1\.? business|business overview|overview", re.I
)  # fmt: skip
MONEY_WORDS = re.compile(r"revenue|sales|turnover|ebitda|profit|net income|borrowings|debt|cash|capex|depreciation", re.I)


def describes_business(text: str) -> tuple[int, int]:
    """How well the text after a heading such as "Overview" describes a company, and where it starts."""
    best = (0, 0)
    for m in ABOUT.finditer(text):
        excerpt = text[m.start() : m.start() + INTRO_CHARS]
        words = re.findall(
            r"\b(?:company|customers|products|services|design\w*|manufactur\w+|provid\w+|brands?|market\w*|sells?|sale of|subsidiaries)\b",
            excerpt, re.I,
        )  # fmt: skip
        clear = re.match(r"corporate info|general info|nature of|item 1|principal|description|is engaged", m[0], re.I)
        best = max(best, (len(words) + (15 if clear else 0), m.start()), key=lambda b: b[0])
    return best


def pick_pages(path: Path, pages: list[str]) -> list[Page]:
    """The start of the document, its description of the business and the three main statements."""
    statements = find_statements(pages)
    kinds: dict[int, list[str]] = {}
    for kind, numbers in statements.items():
        for n in numbers:
            kinds.setdefault(n, []).append(kind)

    # The name is on the first page with some text on it.
    first = next(i for i, text in enumerate(pages) if len(text) > 100 or i == len(pages) - 1)
    picked = [Page(first + 1, "intro", pages[first][:INTRO_CHARS])]
    about = max(range(len(pages)), key=lambda i: describes_business(pages[i])[0])
    points, start = describes_business(pages[about])
    if points and about + 1 not in kinds:
        picked.append(Page(about + 1, "intro", pages[about][start : start + INTRO_CHARS]))

    for n, found in kinds.items():
        headings = column_headings(path, n)
        picked.append(Page(n, "+".join(found), f"Top of the page:\n{headings}\n\nPage text:\n{pages[n - 1]}" if headings else pages[n - 1]))

    if "pl" not in statements:
        # A short pitch document has no formal statements, so send the pages with the most amounts.
        def amounts(i: int) -> int:
            return sum(bool(MONEY_WORDS.search(line)) for line in numeric_lines(pages[i]))

        rest = [i for i in sorted(range(len(pages)), key=amounts, reverse=True) if amounts(i) and i + 1 not in kinds]
        picked += [Page(i + 1, "other", pages[i]) for i in sorted(rest[:6])]
    return picked


def in_batches(pages: list[Page], limit: int) -> list[list[Page]]:
    """Groups pages so that no group is over limit characters. A page that is too long is split."""
    parts: list[Page] = []
    for page in pages:
        piece = ""
        for line in page.text.splitlines():
            line = line[:limit]
            if piece and len(piece) + len(line) + 1 > limit:
                parts.append(Page(page.number, page.kind, piece))
                piece = ""
            piece += line + "\n"
        if piece:
            parts.append(Page(page.number, page.kind, piece))
    batches: list[list[Page]] = []
    for part in parts:
        if batches and sum(len(p.text) for p in batches[-1]) + len(part.text) <= limit:
            batches[-1].append(part)
        else:
            batches.append([part])
    return batches


# --- the asking price --------------------------------------------------------

REMOVED = "[price removed]"
_PRICE_WORDS = re.compile(
    r"asking (?:price|for)|(?:offer|purchase|sale|deal|transaction|indicative) (?:price|value|consideration)|"
    r"(?:expected|proposed|target) valuation|valuation of|valued at|(?:pre|post)-money|(?:enterprise|equity) value", re.I
)  # fmt: skip
_ASKING = re.compile(r"asking (?:price|for)", re.I)
_UNIT_WORDS = {"lac": "lakh", "cr": "crore", "mn": "million", "m": "million", "bn": "billion", "b": "billion"}
_AMOUNT = re.compile(
    r"(?P<sign>[$€£₹`]|\b(?:Rs\.?|INR|USD|GBP|EUR))?\s*(?<![\d.,])(?P<number>\d[\d,]*(?:\.\d+)?)"
    r"(?:\s*(?P<unit>thousand|lakh|lac|crore|cr|million|mn|billion|bn|m|b)s?\b\.?)?", re.I
)  # fmt: skip


def remove_prices(pages: list[str], price: float | None = None) -> tuple[list[str], list[str]]:
    """Pages without asking prices, and the lines that stated one.
    price is what the user typed, in whole rupees, dollars or pounds."""
    mentions: list[str] = []

    def is_price(m: re.Match) -> bool:
        if price is None or not (m["unit"] or m["sign"]):
            return False
        unit = (m["unit"] or "").lower()
        value = float(m["number"].replace(",", "")) * UNIT_SIZES.get(_UNIT_WORDS.get(unit, unit), 1)
        return abs(value / price - 1) < 0.001

    def scrub(text: str) -> str:
        out, expected = [], False  # expected: the line before named a price without giving it
        for line in text.splitlines():
            named = _PRICE_WORDS.search(line)
            if named or (expected and len(line) < 80):
                # A lone digit is a list number, not a price.
                new = _AMOUNT.sub(lambda m: m[0] if len(m["number"]) == 1 and not (m["unit"] or m["sign"]) else f" {REMOVED}", line)
                if new != line and (_ASKING.search(line) or expected == "asking"):
                    mentions.append(line[:200])
            else:
                new = _AMOUNT.sub(lambda m: f" {REMOVED}" if is_price(m) else m[0], line)
            expected = False
            if named and new == line:
                expected = "asking" if _ASKING.search(line) else "other"
            out.append(new)
        return "\n".join(out)

    return [scrub(p) for p in pages], list(dict.fromkeys(mentions))[:3]


# --- passages about risk -----------------------------------------------------

_RISK_WORDS = {
    r"material uncertainty|substantial doubt|qualified opinion|adverse opinion|material weakness|disclaimer of opinion": 5,
    r"default(?:ed)? in (?:the )?repayment|wilful defaulter|breach of covenant|overdue|insolvency": 4,
    r"\bfraud|embezzle|whistle-?blower|show cause notice|investigation|subpoena": 3,
    r"litigation|lawsuits?|legal proceedings|disputed|contingent liabilit|claims? against|penalt(?:y|ies)|recall": 3,
    r"largest customers?|top (?:five|ten|5|10) customers|single customer|customer concentration|10% or more|major customers?": 4,
    r"depend(?:s|ent|ence)? (?:up)?on|reliance on|loss of (?:any|a) |concentrat": 2,
    r"tariffs?|declin(?:e|ed|ing)|decreas(?:e|ed) in (?:revenue|demand)|exceptional items?|impairment|restructuring": 2,
    r"cyber|data breach|shortage|attrition|related part(?:y|ies)|promoter.{0,30}pledge": 1,
    r"breach|infring|violat|alleg|misstate|overstate|restate|irregularit|unauthori[sz]ed|undisclosed|improper": 3,
    r"terminat|cancel|suspend|revok|expire|ceas(?:e|ed|ing)\b|shut ?down|clos(?:ure|ed down)|discontinu|withdr[ae]w": 2,
    r"\b(?:fire|flood|accident|injur\w+|fatal\w*|explosion|spill|contaminat\w+|defect\w*|outage|disruption)\b": 2,
    r"demand (?:notice|order)|tax demand|disallow|notice from|appeal|tribunal|arbitration|court|jury|settle(?:d|ment)": 2,
    r"covenant|waiver|refinanc|downgrad|write-?(?:off|down)|written off|provision for|doubtful|unpaid|delay(?:s|ed)?\b": 2,
    r"resign|vacan|strike|unrest|relative of|interest[- ]free|without interest|sole supplier|single (?:source|supplier|site|plant)": 2,
    r"lost|losing|lower|fell|weak|adverse|shortfall|unable|fail(?:ed|ure|s)|reduc(?:e|ed|tion) (?:its|their|orders|purchases)": 1,
}
# Every audit report has these sentences.
_STANDARD = re.compile(
    r"material misstatement|reasonable assurance|professional skepticism|going concern basis|ability to continue as a going concern|"
    r"those charged with governance|we have not (?:come across|received)|no (?:material )?fraud|table of contents", re.I
)  # fmt: skip

_FACTS = re.compile(r"(?:account(?:ed|ing)? for|represent(?:ed|s|ing)?|contribut\w+|declined|decreased|fell).{0,80}\d\s?%", re.I | re.S)
_MAYBE = re.compile(r"\b(?:may|could|might|would)\b", re.I)


_DETAIL = re.compile(r"[$₹€]\s?\d|\d\s?%|\b20\d\d\b|\b(?:crore|lakh|million|billion)\b")


def risk_points(passage: str) -> int:
    """How likely it is that a passage reports a problem."""
    points = 0
    for words, weight in _RISK_WORDS.items():
        points += weight * min(len({m[0].casefold() for m in re.finditer(words, passage, re.I)}), 2)
    points += 3 if _FACTS.search(passage) else 0
    points += min(len(_DETAIL.findall(passage)), 3)  # real problems come with dates and amounts
    points -= 4 * len(_STANDARD.findall(passage)) + min(len(_MAYBE.findall(passage)), 4)
    return points


def risk_passages(pages: list[str], count: int, size: int, per_page_limit: int | None = 2) -> list[tuple[int, str]]:
    """The passages most likely to describe a risk, as (page number, text), in page order."""
    scored = []
    for number, text in enumerate(pages, start=1):
        passage = ""
        for line in [*text.splitlines(), None]:
            if line is None or len(passage) + len(line) + 1 > size:
                letters = sum(ch.isalpha() for ch in passage) / max(len(passage), 1)
                points = risk_points(passage)
                if points > 0 and letters > 0.6:  # tables have few letters
                    scored.append((points, number, passage.strip()))
                passage = ""
            passage += f"{line or ''}\n"
    scored.sort(key=lambda s: -s[0])
    chosen, per_page = [], {}
    for _, number, passage in scored:
        if len(chosen) < count and (per_page_limit is None or per_page.get(number, 0) < per_page_limit):
            per_page[number] = per_page.get(number, 0) + 1
            chosen.append((number, passage[:size]))
    return sorted(chosen, key=lambda c: c[0])


_UNIT_NOTE = re.compile(
    r"(?:\bin|[₹`$£€(]|\brs\.?|\binr|\busd)\s*(?:₹|`|rs\.?|inr|usd|us\$|[$£€])?\s*(?:in\s+)?(thousand|lakh|lac|crore|million|billion)s?\b", re.I
)  # fmt: skip


# British style: "£'000", "£000" and "£m".
_SHORT_NOTE = re.compile(r"[£€$]\s?(?:['’‘`]?000s?|mn?)\b(?![,.]\d)", re.I)


def printed_unit(text: str) -> str | None:
    """The unit a statement says it uses, such as "(Rs. in Crores)"."""
    if short := _SHORT_NOTE.search(text):
        return "thousand" if "0" in short[0] else "million"
    m = _UNIT_NOTE.search(text)
    return _UNIT_WORDS.get(m[1].lower(), m[1].lower()) if m else None
