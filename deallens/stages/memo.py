"""Stage 6: the LLM explains the result, and Python fills in every number."""

import json
import re

from deallens.engine.text_checks import PLACEHOLDER, fill, placeholder_problems, stray_numbers
from deallens.llm.base import AnswerError, LLMError, LLMProvider, ask, load_prompt
from deallens.schemas import Deal, Financials, MemoDraft, PeerSet, QuantFlag, Range, Risks, Valuation, Verdict

SUMMARY_CHARS = 500
MEANINGS = {
    "Strong Buy": "The price is well below fair value and the risk is low.",
    "Buy with Protections": "The price is well below fair value, but the risks need deal terms that limit them.",
    "Potential Value Trap": "The price looks low, but the high risk may be the reason.",
    "Fair Deal / Negotiate": "The price is close to fair value. It is neither cheap nor expensive.",
    "Negotiate Down": "The price is close to fair value, but the risks call for a lower one.",
    "Overpriced": "The price is well above fair value.",
    "Hard Pass": "The price is too high for the risk.",
    "Valuation Only": "No asking price was given, so there is nothing to judge.",
    "Manual Review": "The data isn't good enough for an automatic verdict.",
}
VERDICTS = ("Strong Buy", "Buy with Protections", "Potential Value Trap", "Negotiate Down", "Hard Pass")


def money(value: float, deal: Deal) -> str:
    unit = "" if deal.unit_scale == "one" else f" {deal.unit_scale}"
    return f"{deal.currency} {value:,.{0 if abs(value) >= 100 else 1}f}{unit}"


def ratio_text(flag: QuantFlag, deal: Deal) -> str:
    if flag.value is None:
        return "not meaningful, because EBITDA is not positive"
    if flag.metric == "Net loss":
        return money(flag.value, deal)
    if flag.metric == "EBITDA margin drop":
        return f"{flag.value * 100:.1f} points"
    return f"{flag.value:.1f}x"


def plain(text: str) -> str:
    """Outside text on one line, with Markdown and HTML switched off."""
    return re.sub(r"([\\`*_\[\]<>|#])", r"\\\1", " ".join(text.split()))


def memo_values(
    deal: Deal, fin: Financials, peers: PeerSet, val: Valuation, risks: Risks, verdict: Verdict
) -> dict[str, str]:
    """Every number the memo may use, already formatted."""
    values: dict[str, str] = {}

    def add_money(name: str, value: float | None) -> None:
        if value is not None:
            values[name] = money(value, deal)

    def add_range(name: str, r: Range | None) -> None:
        for point in ("low", "mid", "high"):
            add_money(f"{name}.{point}", getattr(r, point) if r else None)

    add_money("revenue", fin.revenue)
    add_money("ebitda", fin.ebitda)
    if (fin.revenue_prior or 0) > 0:
        values["revenue_growth"] = f"{fin.revenue / fin.revenue_prior - 1:.1%}"
    if fin.expected_growth is not None:
        values["expected_revenue_growth"] = f"{fin.expected_growth:.1%}"
    if fin.ebitda is not None:
        values["ebitda_margin"] = f"{fin.ebitda / fin.revenue:.1%}"
    add_money("net_debt" if val.net_debt >= 0 else "net_cash", abs(val.net_debt))
    add_range("blended", val.blended)
    add_range("comps", val.comps.equity if val.comps else None)
    add_range("dcf", val.dcf.equity if val.dcf else None)
    add_range("learned", val.ml_model if val.assumptions.settings.blend.learned_weight else None)
    if val.comps:
        values["peer_multiple"] = f"{val.comps.multiple.mid:.1f}x"
    if val.dcf:
        values["discount_rate"] = f"{val.dcf.wacc.wacc:.1%}"
    values["peer_count"] = str(val.peer_count)
    add_money("asking_price", deal.asking_price_equity)
    if verdict.price_gap_pct is not None:
        values["price_gap"] = f"{abs(verdict.price_gap_pct):.0%}"
    add_money("offer.low", verdict.offer_low)
    add_money("offer.high", verdict.offer_high)
    counted = [f.severity for f in risks.quant_flags] + [f.severity for f in risks.qual_flags if f.verified]
    values["risk.high_count"] = str(counted.count("high"))
    values["risk.medium_count"] = str(counted.count("medium"))
    for i, ratio in enumerate(risks.quant_flags, start=1):
        values[f"risk.r{i}.value"] = ratio_text(ratio, deal)
    for i, flag in enumerate(risks.qual_flags, start=1):
        if flag.verified:
            values[f"risk.q{i}.quote"] = f'"{plain(flag.quote)}"'
    return values


def price_position(verdict: Verdict, val: Valuation) -> str | None:
    gap = verdict.price_gap_pct
    if gap is None:
        return None
    near = "close to it, but " if abs(gap) <= val.assumptions.settings.verdict.fair_band else ""
    return near + ("above" if gap > 0 else "below") + " the fair midpoint"


def describe(
    deal: Deal, fin: Financials, peers: PeerSet, val: Valuation, risks: Risks, verdict: Verdict, values: dict[str, str]
) -> str:
    facts = {
        "company": deal.company_name,
        "business": fin.business_summary[:SUMMARY_CHARS],
        "verdict": verdict.verdict,
        "verdict_meaning": MEANINGS[verdict.verdict],
        "reasons": verdict.reasons,
        "price_position": price_position(verdict, val),
        "confidence": val.confidence,
        "warnings": val.warnings,
        "peers": [p.name for p in peers.selected],
        "risk_tier": risks.risk_tier,
        "ratio_risks": [
            {"id": f"r{i}", "metric": f.metric, "severity": f.severity}
            for i, f in enumerate(risks.quant_flags, start=1)
        ],
        "written_risks": [
            {"id": f"q{i}", "severity": f.severity, "summary": f.summary}
            for i, f in enumerate(risks.qual_flags, start=1)
            if f.verified
        ],
        "not_checked": risks.notes,
        "placeholders": values,
    }
    return json.dumps(facts, ensure_ascii=False)


def check_draft(draft: MemoDraft, values: dict[str, str], names: list[str], verdict: str) -> None:
    text = "\n".join([draft.summary, draft.valuation, draft.risks, *draft.next_steps])
    problems = placeholder_problems(text, values)
    if typed := stray_numbers(text, names):
        problems.append(f"numbers or units typed outside placeholders: {', '.join(typed[:8])}")
    wrong = [v for v in VERDICTS if v != verdict and v.casefold() in text.casefold()]
    if wrong:
        problems.append(f"the verdict is {verdict}, not {', '.join(wrong)}")
    if problems:
        raise AnswerError("; ".join(problems))


def render(
    draft: MemoDraft,
    values: dict[str, str],
    deal: Deal,
    fin: Financials,
    peers: PeerSet,
    val: Valuation,
    risks: Risks,
    verdict: Verdict,
) -> str:
    def prose(text: str) -> str:
        return fill(" ".join(text.split()), values)

    def row(label: str, name: str) -> list[str]:
        if f"{name}.mid" not in values:
            return []
        return [f"| {label} | {values[f'{name}.low']} | {values[f'{name}.mid']} | {values[f'{name}.high']} |"]

    out = [f"# Deal memo: {plain(deal.company_name)}", "", f"**Verdict: {verdict.verdict}**", ""]
    if "asking_price" in values:
        out.append(f"- Asking price for all the shares: {values['asking_price']}")
    if "blended.mid" in values:
        out.append(f"- Fair value: {values['blended.mid']} ({values['blended.low']} to {values['blended.high']})")
    if "offer.high" in values:
        out.append(f"- Suggested offer: {values['offer.low']} to {values['offer.high']}")
    checked = ["financial ratios"] + ["recent news"] * bool(risks.news_count)
    if risks.passage_count:
        checked.append(f"parts of the {risks.filing or 'PDF'}")
    checked = " and ".join([", ".join(checked[:-1]), checked[-1]]) if len(checked) > 1 else checked[0]
    out += [f"- Risk: {risks.risk_tier} (only {checked} were checked)", f"- Confidence in the valuation: {val.confidence}"]
    if val.typical_error:
        out[-1] += f" (in our test, half of such values missed the market price by more than {val.typical_error:.0%})"
    out += [f"- Figures: {fin.period_type} to {fin.period_end}"]
    out += ["", "## Summary", "", prose(draft.summary), "", "## Valuation", "", prose(draft.valuation), ""]
    out += ["| Equity value | Low | Middle | High |", "|---|---|---|---|"]
    out += row("Comparable companies", "comps") + row("DCF", "dcf") + row("Learned from many companies", "learned") + row("Blended", "blended")
    if peers.selected:
        out += ["", f"Compared with: {', '.join(plain(p.name) for p in peers.selected)}."]

    out += ["", "## Risks", "", prose(draft.risks), ""]
    for i, ratio in enumerate(risks.quant_flags, start=1):
        out.append(f"- **{ratio.severity.capitalize()}:** {ratio.metric}: {values[f'risk.r{i}.value']}")
    for flag in risks.qual_flags:
        mark = "" if flag.verified else " (unverified, not counted)"
        out.append(f"- **{flag.severity.capitalize()}{mark}:** {plain(flag.summary)}")
        out.append(f'  - "{plain(flag.quote)}" ({plain(flag.source)})')
    if not risks.quant_flags and not risks.qual_flags:
        out.append("- No risk flags were found.")
    if risks.protections:
        out += ["", "Protections to ask for:", ""] + [f"- {plain(p)}" for p in risks.protections]

    out += ["", "## Next steps", ""] + [f"- {prose(step)}" for step in draft.next_steps]
    limits = val.warnings + risks.notes + fin.flags
    if limits:
        out += ["", "## Limits of this memo", ""] + [f"- {plain(note)}" for note in limits]
    out += ["", "---", "", "The text was written by an AI model and the numbers were calculated in code. Not investment advice."]
    return "\n".join(out) + "\n"


def without_bad_sentences(draft: MemoDraft, values: dict[str, str], names: list[str]) -> MemoDraft:
    """Drops the sentences with a number the LLM typed itself or a placeholder it made up. The rest is still good."""

    def keep(text: str) -> str:
        sentences = re.split(r"(?<=[.!?])\s+", text.strip())
        return " ".join(s for s in sentences if not stray_numbers(s, names) and not set(PLACEHOLDER.findall(s)) - set(values))

    return MemoDraft(
        summary=keep(draft.summary),
        valuation=keep(draft.valuation) or "The table below shows what each method gives.",
        risks=keep(draft.risks) or "The risks found are listed below.",
        next_steps=[step for step in map(keep, draft.next_steps) if step],
    )


async def write_memo(
    deal: Deal,
    fin: Financials,
    peers: PeerSet,
    val: Valuation,
    risks: Risks,
    verdict: Verdict,
    provider: LLMProvider,
) -> str:
    values = memo_values(deal, fin, peers, val, risks, verdict)
    names = [deal.company_name, *(p.name for p in peers.selected)]
    last: list[MemoDraft] = []

    def check(draft: MemoDraft) -> None:
        last.append(draft)
        check_draft(draft, values, names, verdict.verdict)

    facts = describe(deal, fin, peers, val, risks, verdict, values)
    try:
        draft = await ask(provider, load_prompt("memo"), facts, MemoDraft, check=check)
    except LLMError as failed:
        if not last:
            raise
        draft = without_bad_sentences(last[-1], values, names)
        if not draft.summary or not draft.next_steps:
            raise
        try:
            check_draft(draft, values, names, verdict.verdict)
        except AnswerError:  # something else is wrong
            raise failed from None
    return render(draft, values, deal, fin, peers, val, risks, verdict)
