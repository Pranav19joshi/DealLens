"""Command line: python -m deallens TCS.NS"""

import argparse
import asyncio
import sys

from dotenv import load_dotenv

from deallens.data.fx import get_rate
from deallens.data.market import YahooSource
from deallens.data.filings import fetch_filing
from deallens.data.news import fetch_news
from deallens.llm.base import LLMError
from deallens.llm.providers import make_provider
from deallens.pipeline import RunFailed, run_ticker
from deallens.schemas import Financials, MarketCheck, PeerSet, Range, Risks, Status, Verdict


def _line(label: str, r: Range) -> str:
    return f"  {label:<10}{r.low:>16,.0f}{r.mid:>16,.0f}{r.high:>16,.0f}"


def report(folder, valuation) -> str:
    def read(name, model):
        return model.model_validate_json((folder / name).read_text(encoding="utf-8"))

    fin = read("financials.json", Financials)
    peers = read("peers.json", PeerSet)
    check = read("market_check.json", MarketCheck)
    risks = read("risks.json", Risks)
    verdict = read("verdict.json", Verdict)
    status = read("status.json", Status)

    out = [
        "",
        f"{fin.company_name} ({fin.currency} {fin.unit_scale}, {fin.period_type} to {fin.period_end})",
        f"  Revenue {fin.revenue:,.0f}   EBITDA {fin.ebitda:,.0f} ({fin.ebitda / fin.revenue:.1%})",
        "",
        f"  {'Equity':<10}{'Low':>16}{'Middle':>16}{'High':>16}",
    ]
    if valuation.comps:
        out.append(_line("Comps", valuation.comps.equity))
    if valuation.dcf:
        out.append(_line("DCF", valuation.dcf.equity))
    if valuation.blended:
        out.append(_line("Blended", valuation.blended))
        out.append(
            f"\n  Market value {check.market_cap:,.0f}; "
            f"the middle estimate is {check.fair_vs_market_pct:+.0%} against it"
        )
    out.append(f"  Confidence: {valuation.confidence}")
    out.append(f"\n  Peers ({len(peers.selected)}, {peers.primary_multiple})")
    for p in peers.selected:
        multiple = p.ev_revenue if p.by_sales else getattr(p, peers.primary_multiple)
        odd = "  (operating income and EBIT far apart)" if any("bad data" in f for f in p.flags) else ""
        out.append(f"    {p.ticker:<16}{multiple:>7.1f}x  {p.name}{" (of sales)" * p.by_sales}{odd}")
    out += [f"  Warning: {w}" for w in valuation.warnings]
    out += [f"  Note: {f}" for f in fin.flags]
    out.append(f"\n  Risk: {risks.risk_tier}")
    for r in risks.quant_flags:
        out.append(f"    {r.severity:<7} {r.metric}" + ("" if r.value is None else f" {r.value:,.2f}"))
    for q in risks.qual_flags:
        out.append(f"    {q.severity:<7} {q.summary}" + ("" if q.verified else "  (unverified, not counted)"))
    out += [f"  Note: {n}" for n in risks.notes]
    out.append(f"\n  VERDICT: {verdict.verdict}")
    if verdict.offer_high is not None:
        out.append(f"  Suggested offer: {verdict.offer_low:,.0f} to {verdict.offer_high:,.0f}")
    out.append(f"\n  Memo: {folder / 'deal_memo.md'}")
    out.append(f"  AI tokens used: {sum(s.tokens or 0 for s in status.stages.values()):,}")
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(prog="deallens", description="Value a listed company")
    parser.add_argument("tickers", nargs="+", help="Yahoo tickers, e.g. TCS.NS MSFT")
    parser.add_argument("--price", type=float, help="asking price for all the equity, in the run's unit")
    args = parser.parse_args()
    if args.price is not None and len(args.tickers) > 1:
        parser.error("--price works with one ticker")
    sys.stdout.reconfigure(encoding="utf-8")
    load_dotenv()

    try:
        provider = make_provider()
    except LLMError as e:
        print(e)
        return 1

    async def run_all() -> int:
        source, failures = YahooSource(), 0
        for ticker in args.tickers:
            try:
                print(report(*await run_ticker(ticker, provider, source, get_rate, fetch_news, args.price, get_filing=fetch_filing)), flush=True)
            except RunFailed as e:
                failures += 1
                print(f"\n{ticker}: {e}", flush=True)
        return failures

    return 1 if asyncio.run(run_all()) else 0


if __name__ == "__main__":
    sys.exit(main())
