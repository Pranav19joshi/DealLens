"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import DcfLab from "@/components/DcfLab";
import Memo from "@/components/Memo";
import Peers from "@/components/Peers";
import Risks from "@/components/Risks";
import { ErrorNote, Section, Spinner } from "@/components/ui";
import ValueChart from "@/components/ValueChart";
import { call, documentUrl, money, pct, verdictTone, type Overrides, type Run, type Valuation, type Verdict } from "@/lib/api";

const NONE: Overrides = { growth: null, discount_rate: null, terminal_growth: null, ebit_margin: null, excluded_peers: [] };
/** Further than this from the market value, the page shows a warning. The verdict doesn't use it. */
const FAR = 0.3;
const same = (a: Overrides, b: Overrides) =>
  JSON.stringify({ ...a, excluded_peers: [...a.excluded_peers].sort() }) === JSON.stringify({ ...b, excluded_peers: [...b.excluded_peers].sort() });

export default function Results({ run, send, edit }: { run: Run; send: (action: string, body?: unknown) => Promise<void>; edit?: () => void }) {
  const deal = run.deal!;
  const base = run.base!;
  const saved = useMemo<Overrides>(() => ({ ...NONE, ...run.valuation!.overrides }), [run.valuation]);
  const [draft, setDraft] = useState<Overrides>(saved);
  const [preview, setPreview] = useState<{ valuation: Valuation; verdict: Verdict } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const dirty = !same(draft, saved);
  const working = run.state === "running";

  // Python does the math shortly after you stop dragging. Nothing is saved.
  useEffect(() => {
    if (!dirty) {
      setPreview(null);
      return;
    }
    const stop = new AbortController();
    const timer = setTimeout(async () => {
      try {
        setPreview(await call(`/runs/${encodeURIComponent(run.run_id)}/preview`, draft, stop.signal));
        setError("");
      } catch (e) {
        if (!stop.signal.aborted) setError((e as Error).message);
      }
    }, 150);
    return () => {
      clearTimeout(timer);
      stop.abort();
    };
  }, [draft, dirty, run.run_id]);

  async function save() {
    setBusy(true);
    setError("");
    try {
      await send("recalculate", draft);
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
  }

  const shown = dirty ? preview : null;
  const valuation = shown?.valuation ?? run.valuation!;
  const verdict = shown?.verdict ?? run.verdict!;
  const fair = valuation.blended;
  const risks = run.risks!;
  const converted = run.request.price_currency && run.request.price_currency !== deal.currency;
  const market = run.market_check;
  const versusMarket = fair && market ? fair.mid / market.market_cap - 1 : null;

  const share = valuation.assumptions.settings.blend.comps_weight;
  const learned = valuation.ml_model ? valuation.assumptions.settings.blend.learned_weight ?? 0 : 0;
  const chartNote =
    (fair && valuation.ml_model && fair.mid === valuation.ml_model.mid
      ? "With this much debt, only the prices learned from many listed companies are used."
      : valuation.comps && valuation.dcf
      ? `The mix is ${learned ? `${pct(learned, 0)} prices learned from many listed companies, ` : ""}${pct(share * (1 - learned), 0)} similar companies and ${pct((1 - share) * (1 - learned), 0)} future cash.`
      : learned
        ? `The mix is ${pct(learned, 0)} prices learned from many listed companies and ${pct(1 - learned, 0)} similar companies.`
        : "Only one method could be used.") +
    (versusMarket === null
      ? ""
      : ` It is ${pct(Math.abs(versusMarket), 0)} ${versusMarket > 0 ? "above" : "below"} the stock market's value of ${money(market!.market_cap, deal.currency)}.`);

  return (
    <div className="space-y-6 pb-20">
      <header className="animate-rise">
        <Link href="/" className="text-[13px] text-soft hover:text-ink">← All runs</Link>
        <div className="mt-4 flex flex-wrap items-end justify-between gap-4">
          <div className="min-w-0">
            <p className="font-mono text-sm text-dim">
              {deal.ticker ?? (run.request.typed ? "Private" : "PDF")} · {run.financials?.period_type === "TTM" ? "12 months" : run.financials?.period_type} to {run.financials?.period_end}
            </p>
            <h1 className="mt-1 text-3xl font-semibold tracking-[-0.035em] text-balance sm:text-4xl">{deal.company_name}</h1>
          </div>
          {run.extraction && (
            <div className="flex gap-2">
              {!run.request.typed && <a className="btn" href={documentUrl(run.run_id)} target="_blank" rel="noopener noreferrer">Open PDF</a>}
              {edit && <button className="btn" onClick={edit}>Change figures</button>}
            </div>
          )}
        </div>
      </header>

      <section className="card grid animate-rise overflow-hidden lg:grid-cols-[1.1fr_1fr]" aria-live="polite">
        <div className="border-b border-line p-6 sm:p-8 lg:border-r lg:border-b-0">
          <p className="text-[13px] text-soft">Verdict</p>
          <p className="mt-2 flex items-center gap-3 text-3xl font-semibold tracking-[-0.03em] sm:text-4xl">
            <Dot tone={verdictTone(verdict.verdict)} />
            {verdict.verdict}
          </p>
          <ul className="mt-4 space-y-1.5 text-sm text-soft">
            {verdict.reasons.map((r) => (
              <li key={r}>{r}.</li>
            ))}
          </ul>
          {verdict.offer_high !== null && (
            <p className="mt-5 text-sm">
              <span className="text-soft">Suggested offer </span>
              <span className="font-medium tabular-nums">{money(verdict.offer_low, deal.currency)} to {money(verdict.offer_high, deal.currency)}</span>
            </p>
          )}
        </div>
        <dl className="grid grid-cols-2 gap-px bg-line">
          <Stat label="Fair value" value={fair ? money(fair.mid, deal.currency) : "–"} note={fair ? `${money(fair.low, deal.currency)} to ${money(fair.high, deal.currency)}` : "Can't be valued reliably"} />
          <Stat
            label="Asking price"
            value={money(deal.asking_price_equity, deal.currency)}
            note={
              verdict.price_gap_pct === null
                ? "None given"
                : `${pct(Math.abs(verdict.price_gap_pct), 0)} ${verdict.price_gap_pct > 0 ? "above" : "below"} fair value` +
                  (converted ? `. You typed ${money(run.request.asking_price, run.request.price_currency)}` : "")
            }
          />
          <Stat label="Risk" value={risks.risk_tier} note={risks.filing ? "From ratios, news and a company filing" : risks.passage_count ? "From ratios and parts of the PDF" : risks.news_count || risks.qual_flags.length ? "From ratios and news headlines" : "From ratios only"} />
          <Stat label="Confidence" value={valuation.confidence} note={`${valuation.typical_error ? `In our test, half of such values missed the market price by more than ${pct(valuation.typical_error, 0)}.` : "How well the data and the methods agree."} ${valuation.peer_count} similar companies`} />
        </dl>
      </section>

      <Section title="Fair value of all the shares" note={chartNote}>
        {versusMarket !== null && Math.abs(versusMarket) > FAR && (
          <p className="mb-6 rounded-lg border border-warn/30 bg-warn/10 px-4 py-3 text-sm text-warn">
            Our value is far from the stock market&apos;s. The market may know something this model doesn&apos;t, so don&apos;t rely on the verdict alone.
          </p>
        )}
        <ValueChart valuation={valuation} price={deal.asking_price_equity} currency={deal.currency} />
      </Section>

      <DcfLab run={run} valuation={valuation} draft={draft} base={base} onChange={(change) => setDraft({ ...draft, ...change })} />
      <Peers run={run} excluded={draft.excluded_peers} onChange={(excluded_peers) => setDraft({ ...draft, excluded_peers })} />
      <Risks risks={risks} currency={deal.currency} runId={run.run_id} />
      <Memo run={run} dirty={dirty} send={send} />

      {(valuation.warnings.length > 0 || (run.financials?.flags.length ?? 0) > 0) && (
        <Section title="Keep in mind">
          <ul className="space-y-2 text-sm text-soft">
            {[...new Set([...valuation.warnings, ...run.financials!.flags])].map((w) => (
              <li key={w} className="flex gap-3">
                <span className="text-dim">–</span>
                {w}
              </li>
            ))}
          </ul>
        </Section>
      )}

      {error && !dirty && <ErrorNote>{error}</ErrorNote>}
      {(dirty || !same(saved, NONE)) && (
        <div className="sticky bottom-5 z-20 mx-auto flex w-fit max-w-full animate-rise flex-wrap items-center justify-center gap-3 rounded-xl border border-edge bg-raised/95 py-2.5 pr-2.5 pl-4 text-sm shadow-2xl shadow-black backdrop-blur">
          <span className={error ? "text-bad" : "text-soft"}>
            {error || (working ? "You can save when the memo is finished" : dirty ? "Showing your changes, not saved yet" : "Using your saved changes")}
          </span>
          {!same(draft, NONE) && (
            <button className="btn h-8" onClick={() => setDraft(NONE)} disabled={busy}>Reset</button>
          )}
          {dirty && (
            <button className="btn btn-main h-8" onClick={save} disabled={busy || working}>
              {busy && <Spinner />}Save
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function Stat({ label, value, note }: { label: string; value: string; note: string }) {
  return (
    <div className="bg-panel p-5 sm:p-6">
      <dt className="text-[13px] text-soft">{label}</dt>
      <dd className="mt-1.5 text-xl font-semibold tracking-[-0.02em] sm:text-2xl">{value}</dd>
      <dd className="mt-1 text-xs text-dim">{note}</dd>
    </div>
  );
}

const DOTS = { good: "bg-good", warn: "bg-warn", bad: "bg-bad", info: "bg-info", none: "bg-dim" };
const Dot = ({ tone }: { tone: keyof typeof DOTS }) => <span className={`size-3 shrink-0 rounded-full ${DOTS[tone]}`} />;
