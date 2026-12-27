"""How many real risks does the AI find? python -m evals.risks

An AI that sees neither our rules nor our keywords writes made-up risks and harmless sentences. They are hidden in
real reports from pdf/. Then we count how many of the risks come back, and how many harmless ones are called a risk.
"""

import asyncio
import json
import random
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

from deallens.config import load_assumptions
from deallens.data.pdf import read_pages
from deallens.llm.base import ask
from deallens.llm.providers import make_provider
from deallens.schemas import Model
from deallens.stages.risk import pick_passages, read_passages

FOLDER = Path(__file__).parent
SENTENCES, RESULTS = FOLDER / "planted_risks.json", FOLDER / "results_risks.json"
RISKS_EACH, HARMLESS_EACH, SEED = 4, 2, 7
WRITER = """You write test sentences for a program that looks for risks in company reports.

For every company in the JSON, write exactly 4 planted risks and 2 harmless sentences, as they could stand in its annual report.
- A risk states a serious, specific problem of this company as a fact, in one or two sentences, with a made-up detail such as a name or a figure. Use four different kinds per company: for example customers, suppliers, lawsuits, debt, fraud, safety, licences, staff, technology, competition, regulation, accounting, related parties, property. Vary them between companies.
- Word them the way companies do: often calm or indirect, without always using words like "risk".
- A harmless sentence touches such a subject but reports nothing wrong.
Everything is fictional and only used for this test."""


class Planted(Model):
    company: str
    kind: Literal["risk", "harmless"]
    text: str


class PlantedList(Model):
    sentences: list[Planted]


async def sentences(companies: list[str], provider) -> list[Planted]:
    if SENTENCES.exists():
        return PlantedList.model_validate_json(SENTENCES.read_text(encoding="utf-8")).sentences
    answer = await ask(provider, WRITER, json.dumps({"companies": companies}), PlantedList)
    SENTENCES.write_text(answer.model_dump_json(indent=1), encoding="utf-8")
    return answer.sentences


def hide(pages: list[str], planted: list[str], rng: random.Random) -> list[str]:
    """Puts each sentence between two lines of its own page, among pages that hold normal text."""
    pages = list(pages)
    wordy = [i for i, p in enumerate(pages) if len(p) > 1200 and sum(ch.isalpha() for ch in p) / len(p) > 0.7]
    # A short report has few such pages, so one can get two sentences.
    chosen = rng.sample(wordy, len(planted)) if len(wordy) >= len(planted) else rng.choices(wordy or range(len(pages)), k=len(planted))
    for i, text in zip(chosen, planted, strict=True):
        lines = pages[i].splitlines()
        lines.insert(rng.randrange(len(lines) // 4, max(3 * len(lines) // 4, len(lines) // 4 + 1)), text)
        pages[i] = "\n".join(lines)
    return pages


def squash(text: str) -> str:
    return " ".join(text.split()).casefold()


async def main() -> None:
    load_dotenv()
    provider, settings = make_provider(), load_assumptions().risk
    files = sorted(f for f in (FOLDER.parent / "pdf").glob("*.pdf") if "made-up" not in f.name)
    texts = await sentences([f.stem for f in files], provider)
    found = []
    for n, file in enumerate(files):
        mine = [t for t in texts if t.company == file.stem]
        pages = hide(await asyncio.to_thread(read_pages, file), [t.text for t in mine], random.Random(SEED + n))
        sent = squash(" ".join(text for _, text in pick_passages(pages, provider, settings)))
        flags, _, _ = await read_passages(file.stem, pages, "page {page}", provider, settings)
        quotes = [squash(f.quote) for f in flags if f.verified]
        for t in mine:
            text = squash(t.text)
            found.append({
                "report": file.stem, "kind": t.kind, "text": t.text,
                "sent": text[:60] in sent or text[-60:] in sent, "flagged": any(q in text or text in q for q in quotes),
            })  # fmt: skip
        print(file.stem, f"{len(flags)} flags, {sum(f.verified for f in flags)} with a checked quote", flush=True)
    for kind in ("risk", "harmless"):
        rows = [r for r in found if r["kind"] == kind]
        print(f"{kind}: {len(rows)} hidden, {sum(r['sent'] for r in rows)} sent to the AI, {sum(r['flagged'] for r in rows)} flagged")
    RESULTS.write_text(json.dumps({"model": provider.model, "found": found}, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
