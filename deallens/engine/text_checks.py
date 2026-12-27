"""Checks on text written by the LLM: quotes must be real, and numbers must come from Python."""

import re
import unicodedata

DASH = r"[\-\u2010-\u2015\u2212]"


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).casefold().replace("\u00ad", "")
    s = re.sub(rf"(?<![^\s(]){DASH}(?=[$€£₹]?\d)", "~", s)  # real minus sign
    s = re.sub(r"(?<=\d)\s+(?=\d)", "_", s)  # keep separate numbers apart
    return re.sub(rf"(?:{DASH}|[\s'\"\u2018\u2019\u201c\u201d])+", "", s)


def quote_ok(quote: str, source: str) -> bool:
    n = norm(quote)
    if len(n) < 20:
        return False
    # A quote can't start or end partway through a number.
    start = r"(?<![\d.,~(])" if n[0].isdigit() else ""
    end = r"(?![.,]?\d)" if n[-1].isdigit() else ""
    return re.search(start + re.escape(n) + end, norm(source)) is not None


def numbers_in(text: str) -> set[str]:
    return {n.replace(",", "") for n in re.findall(r"\d+(?:[.,]\d+)*", text)}


# --- memo numbers ------------------------------------------------------------

PLACEHOLDER = re.compile(r"\{\{\s*([\w.]+)\s*\}\}")

_MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
    r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_DAY = r"(?:0?[1-9]|[12]\d|3[01])"
_YEAR = r"(?:19|20)\d{2}"
_ALLOWED = re.compile(
    rf"(?<![\w.,])(?:Year (?:10|[1-9])|FY(?:{_YEAR}|\d{{2}})|Q[1-4]|10-[KQ]|{_YEAR}-\d{{2}}-\d{{2}}|"
    rf"{_DAY} {_MONTH} {_YEAR}|{_MONTH} {_DAY}, {_YEAR}|{_MONTH} {_YEAR})(?![.,]?\d|\s?%|\w)"
)
# Catches amounts written in words, such as "forty-five crore".
_UNITS = re.compile(
    r"[%$€£₹]|\b(?:percent|per cent|hundreds?|thousands?|lakhs?|crores?|millions?|billions?|trillions?)\b", re.I
)


def stray_numbers(text: str, names: list[str]) -> list[str]:
    """Numbers and units typed outside a placeholder. names may contain digits, such as 3M."""
    text = PLACEHOLDER.sub(" ", text)
    for name in sorted(filter(None, names), key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", " ", text)
    text = _ALLOWED.sub(" ", text)
    typed = [word for word in text.split() if any(ch.isnumeric() for ch in word)]
    return typed + _UNITS.findall(text)


def placeholder_problems(text: str, values: dict[str, str]) -> list[str]:
    problems = [f"unknown placeholder {n}" for n in PLACEHOLDER.findall(text) if n not in values]
    if re.search(r"[{}]", PLACEHOLDER.sub("", text)):
        problems.append("broken placeholder brackets")
    return problems


def fill(text: str, values: dict[str, str]) -> str:
    """One pass, so a filled-in quote can't add placeholders of its own."""
    return PLACEHOLDER.sub(lambda m: values[m[1]], text)
