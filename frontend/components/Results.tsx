"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import DcfLab from "@/components/DcfLab";
import Memo from "@/components/Memo";
import Peers from "@/components/Peers";
import PriceScale from "@/components/PriceScale";
import Risks from "@/components/Risks";
import { ErrorNote, Section, Spinner } from "@/components/ui";
import ValueChart from "@/components/ValueChart";
import { call, documentUrl, ELSEWHERE, money, pct, verdictTone, type Overrides, type Run, type Tone, type Valuation, type Verdict } from "@/lib/api";

const TABS = ["value", "peers", "risks", "memo"] as const;
type Tab = (typeof TABS)[number];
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
  const [tab, setTab] = useState<Tab>(() => TABS.find((t) => `#${t}` === window.location.hash) ?? "value");
  const tabsRef = useRef<HTMLDivElement>(null);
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

  const tone = verdictTone(verdict.verdict);
  const found = risks.quant_flags.length + risks.qual_flags.length;
  const memoState = run.state === "running" ? "busy" : run.status.stages.memo.state === "failed" || run.status.memo_stale || !run.memo ? "attention" : null;
  const tabs: { key: Tab; label: string; count?: number }[] = [
    { key: "value", label: "Value" },
    { key: "peers", label: "Similar companies", count: valuation.peer_count },
    { key: "risks", label: "Risks", count: found },
    { key: "memo", label: "Memo" },
  ];
  const notes = [...new Set([...valuation.warnings, ...(run.financials?.flags ?? [])])].filter((n) => !n.startsWith(ELSEWHERE));

  function open(key: Tab) {
    setTab(key);
    // Keeps the tab after a refresh, and lets you link to it.
    window.history.replaceState(null, "", `#${key}`);
    // Deep in a long tab, start the next one from its top.
    const top = tabsRef.current?.getBoundingClientRect().top ?? 0;
    if (top < 56) window.scrollBy({ top: top - 56 });
  }

  function arrow(e: React.KeyboardEvent) {
    const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const next = tabs[(tabs.findIndex((t) => t.key === tab) + step + tabs.length) % tabs.length].key;
    open(next);
    document.getElementById(`tab-${next}`)?.focus();
  }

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

      <section className="card relative animate-rise overflow-hidden" aria-live="polite">
        <div className="pointer-events-none absolute inset-0 opacity-[0.13]" style={{ background: `radial-gradient(ellipse 55% 90% at 0% 0%, var(--color-${tone === "none" ? "info" : tone}), transparent 70%)` }} />
        <div className="relative grid gap-10 p-6 sm:p-9 lg:grid-cols-[1fr_1.15fr] lg:gap-14">
          <div>
            <p className="text-[13px] text-soft">Verdict</p>
            <p className={`mt-1.5 text-4xl font-semibold tracking-[-0.04em] text-balance sm:text-5xl ${TEXT[tone]}`}>{verdict.verdict}</p>
            <ul className="mt-5 space-y-1.5 text-[15px] leading-relaxed text-[#c4c4c4]">
              {/* The risk level has its own place just below. */}
              {verdict.reasons.filter((r) => !/^Risk tier is \w+$/.test(r)).map((r) => (
                <li key={r}>{r}.</li>
              ))}
            </ul>
            {verdict.offer_high !== null && (
              <p className="mt-5 w-fit rounded-lg border border-edge bg-black/40 px-3.5 py-2 text-sm">
                <span className="text-soft">Suggested offer </span>
                <span className="font-medium tabular-nums">{money(verdict.offer_low, deal.currency)} to {money(verdict.offer_high, deal.currency)}</span>
              </p>
            )}
          </div>
          <PriceScale
            fair={fair}
            currency={deal.currency}
            price={deal.asking_price_equity}
            priceNote={
              (verdict.price_gap_pct === null ? "" : `${pct(Math.abs(verdict.price_gap_pct), 0)} ${verdict.price_gap_pct > 0 ? "above" : "below"} fair value`) +
              (converted ? `, you typed ${money(run.request.asking_price, run.request.price_currency)}` : "")
            }
            market={market?.market_cap ?? null}
            marketNote={versusMarket === null ? "" : `Our value is ${pct(Math.abs(versusMarket), 0)} ${versusMarket > 0 ? "higher" : "lower"}`}
          />
        </div>
        <dl className="relative grid border-t border-line max-sm:divide-y sm:grid-cols-3 sm:divide-x divide-line">
          <Stat label="Risk" value={risks.risk_tier} tone={LEVEL[risks.risk_tier]} note={risks.filing ? "From ratios, news and a company filing" : risks.passage_count ? "From ratios and parts of the PDF" : risks.news_count || risks.qual_flags.length ? "From ratios and news headlines" : "From ratios only"} />
          <Stat label="Confidence" value={valuation.confidence} tone={{ High: "good", Medium: "warn", Low: "bad" }[valuation.confidence] as Tone} note={valuation.typical_error ? `In our test, half of such values missed by over ${pct(valuation.typical_error, 0)}` : "How well the data and the methods agree"} />
          <Stat label="Compared with" value={`${valuation.peer_count} companies`} note={valuation.ml_model ? "Plus prices learned from many more" : "Similar listed companies"} />
        </dl>
        {versusMarket !== null && Math.abs(versusMarket) > FAR && (
          <p className="relative border-t border-line px-6 py-3.5 text-[13px] text-warn sm:px-9">
            Our value is far from the stock market&apos;s. The market may know something this model doesn&apos;t, so don&apos;t rely on the verdict alone.
          </p>
        )}
      </section>

      <div ref={tabsRef} className="sticky top-14 z-20 -mx-5 border-b border-line bg-black/85 px-5 backdrop-blur-md">
        <div className="flex gap-1 overflow-x-auto [scrollbar-width:none]" role="tablist" aria-label="Details" onKeyDown={arrow}>
          {tabs.map(({ key, label, count }) => (
            <button
              key={key}
              id={`tab-${key}`}
              role="tab"
              aria-selected={tab === key}
              aria-controls="details"
              tabIndex={tab === key ? 0 : -1}
              onClick={() => open(key)}
              className={`flex shrink-0 items-center gap-2 border-b-2 px-3 py-3.5 text-sm whitespace-nowrap transition-colors ${tab === key ? "border-ink text-ink" : "border-transparent text-soft hover:text-ink"}`}
            >
              {label}
              {count !== undefined && <span className="rounded-full bg-raised px-1.5 text-xs text-soft tabular-nums">{count}</span>}
              {key === "memo" && memoState === "busy" && <Spinner className="size-3" />}
              {key === "memo" && memoState === "attention" && <span className="size-1.5 rounded-full bg-warn" role="img" aria-label="needs attention" />}
            </button>
          ))}
        </div>
      </div>

      <div key={tab} id="details" role="tabpanel" aria-labelledby={`tab-${tab}`} className="min-h-[60vh] space-y-6">
        {tab === "value" && (
          <>
            <Section
              title="How we got the value"
              note={
                fair && valuation.ml_model && fair.mid === valuation.ml_model.mid
                  ? "Only the prices learned from many listed companies are used, because the other methods don't work for this company."
                  : "Each bar runs from low to high. The mark is the middle."
              }
            >
              <ValueChart valuation={valuation} price={deal.asking_price_equity} currency={deal.currency} />
            </Section>
            <DcfLab run={run} valuation={valuation} draft={draft} base={base} onChange={(change) => setDraft({ ...draft, ...change })} />
            {notes.length > 0 && (
              <Section title="Keep in mind">
                <ul className="list-disc space-y-2 pl-4 text-sm text-soft marker:text-dim">
                  {notes.map((w) => <li key={w} className="pl-1">{w}</li>)}
                </ul>
              </Section>
            )}
          </>
        )}
        {tab === "peers" && <Peers run={run} excluded={draft.excluded_peers} onChange={(excluded_peers) => setDraft({ ...draft, excluded_peers })} />}
        {tab === "risks" && <Risks risks={risks} currency={deal.currency} runId={run.run_id} />}
        {tab === "memo" && <Memo run={run} dirty={dirty} send={send} />}
      </div>

      {error && !dirty && <ErrorNote>{error}</ErrorNote>}
      {(dirty || !same(saved, NONE)) && (
        <div className="sticky bottom-5 z-20 mx-auto flex w-fit max-w-full animate-rise flex-wrap items-center justify-center gap-3 rounded-xl border border-edge bg-raised/95 py-2.5 pr-2.5 pl-4 text-sm shadow-2xl shadow-black backdrop-blur">
          <span className={error ? "text-bad" : "text-soft"}>
            {error || (working ? "You can save when the memo is finished" : dirty ? `With your changes: ${fair ? money(fair.mid, deal.currency) : "no value"}, ${verdict.verdict}` : "Using your saved changes")}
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

const TEXT: Record<Tone, string> = { good: "text-good", warn: "text-warn", bad: "text-bad", info: "text-info", none: "text-ink" };
const FILL: Record<Tone, string> = { good: "bg-good", warn: "bg-warn", bad: "bg-bad", info: "bg-info", none: "bg-dim" };
const LEVEL: Record<string, Tone> = { Low: "good", Medium: "warn", High: "bad" };

function Stat({ label, value, note, tone }: { label: string; value: string; note: string; tone?: Tone }) {
  return (
    <div className="border-line px-6 py-5 sm:px-9 sm:not-first:px-7">
      <dt className="text-[13px] text-soft">{label}</dt>
      <dd className="mt-1 flex items-center gap-2.5 text-lg font-semibold tracking-[-0.02em]">
        {tone && <span className={`size-2 shrink-0 rounded-full ${FILL[tone]}`} />}
        {value}
      </dd>
      <dd className="mt-0.5 text-xs text-dim">{note}</dd>
    </div>
  );
}
