"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ErrorNote, Section, Spinner } from "@/components/ui";
import { call, documentUrl, money, pct, type Checked, type Currency, type Draft, type Figure, type Run, type Unit } from "@/lib/api";

type Row = { now: Figure; prior?: Figure; label: string; hint?: string; from: string[] };

/** `from` lists the rows of the PDF behind each figure. */
const GROUPS: { title: string; rows: Row[] }[] = [
  {
    title: "Profit and loss",
    rows: [
      { now: "revenue", prior: "revenue_prior", label: "Revenue", hint: "Sales only, without other income", from: ["revenue"] },
      { now: "gross_profit", label: "Gross profit", hint: "Leave empty if the PDF doesn't show it", from: ["gross_profit"] },
      { now: "ebit", prior: "ebit_prior", label: "Operating profit (EBIT)", hint: "Before interest and tax, without other income", from: ["operating_income", "profit_before_exceptional", "profit_before_tax", "finance_costs", "other_income"] },
      { now: "da", prior: "da_prior", label: "Depreciation and amortization", from: ["depreciation"] },
      { now: "printed_ebitda", prior: "printed_ebitda_prior", label: "EBITDA as printed", hint: "Used only when one of the two above is missing", from: ["ebitda"] },
      { now: "interest_expense", label: "Interest paid", from: ["finance_costs"] },
      { now: "profit_before_tax", label: "Profit before tax", from: ["profit_before_tax"] },
      { now: "tax", label: "Tax", from: ["tax"] },
      { now: "net_income", label: "Net profit", from: ["net_income"] },
    ],
  },
  {
    title: "Debt and cash",
    rows: [
      { now: "total_debt", label: "Total debt", hint: "Loans and leases, short and long term", from: ["debt"] },
      { now: "lease_debt", label: "Leases in that debt", hint: "Left out of debt for US companies, whose profit already has rent taken out", from: [] },
      { now: "cash", label: "Cash", hint: "With bank deposits and short-term investments", from: ["cash"] },
      { now: "minority_interest", label: "Minority interest", hint: "The part of subsidiaries others own", from: ["minority_interest"] },
    ],
  },
  {
    title: "Cash flow",
    rows: [
      { now: "operating_cash_flow", label: "Cash from operations", from: ["operating_cash_flow"] },
      { now: "capex", label: "CapEx", hint: "Spent on equipment, buildings and software, as a positive number", from: ["capex"] },
    ],
  },
];
const UNITS: [Unit, string][] = [["one", "Full amounts"], ["thousand", "Thousands"], ["lakh", "Lakhs"], ["million", "Millions"], ["crore", "Crores"], ["billion", "Billions"]];
const CURRENCIES: [Currency, string][] = [
  ["INR", "Indian rupees (₹)"], ["USD", "US dollars ($)"], ["GBP", "British pounds (£)"], ["EUR", "Euros (€)"], ["AED", "UAE dirhams"], ["AUD", "Australian dollars"],
  ["CAD", "Canadian dollars"], ["CHF", "Swiss francs"], ["CNY", "Chinese yuan"], ["HKD", "Hong Kong dollars"], ["JPY", "Japanese yen"], ["SGD", "Singapore dollars"],
];
const priceUnit = (c: Currency) => (c === "INR" ? "₹ crore" : c === "USD" ? "$ million" : c === "GBP" ? "£ million" : c === "EUR" ? "€ million" : `${c} million`);
const FIELD = "h-10 w-full rounded-lg border border-edge bg-black px-3 text-sm outline-none transition-colors focus:border-ink disabled:opacity-50";

const show = (v: number | null) => (v === null ? "" : v.toLocaleString("en-US", { maximumFractionDigits: 4 }));
/** Empty is null. Anything that isn't a number is NaN. */
function parse(text: string): number | null {
  const plain = text.replace(/[,\s]/g, "");
  if (plain === "") return null;
  const brackets = plain.match(/^\((.+)\)$/);
  return brackets ? -Number(brackets[1]) : Number(plain);
}

export default function Confirm({ run, confirm, cancel }: { run: Run; confirm: (body: unknown) => Promise<void>; cancel?: () => void }) {
  const { draft: read, sources, warnings, price_mentions } = run.extraction!;
  const typed = run.request.typed;
  const [about, setAbout] = useState<Omit<Draft, "figures">>(() => {
    const { figures: _, ...rest } = read;
    return rest;
  });
  const [text, setText] = useState(() => Object.fromEntries(Object.entries(read.figures).map(([k, v]) => [k, show(v)])) as Record<Figure, string>);
  const [price, setPrice] = useState(show(run.request.asking_price));
  const [chosen, setChosen] = useState<Currency | null>(run.request.price_currency);
  const [checked, setChecked] = useState<Checked | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const figures = Object.fromEntries(Object.entries(text).map(([k, v]) => [k, parse(v)])) as Draft["figures"];
  const bad = Object.values(figures).some(Number.isNaN);
  const amount = parse(price);
  const badPrice = amount !== null && !(amount > 0);
  const priceCurrency = chosen ?? about.currency ?? "INR";
  const body = JSON.stringify({ ...about, currency: about.currency || null, unit: about.unit || null, period_end: about.period_end || null, figures });

  // Python works out the rest shortly after you stop typing. Nothing is saved.
  useEffect(() => {
    if (bad) return;
    const stop = new AbortController();
    const timer = setTimeout(async () => {
      try {
        setChecked(await call<Checked>(`/runs/${encodeURIComponent(run.run_id)}/check`, JSON.parse(body), stop.signal));
        setError("");
      } catch (e) {
        if (!stop.signal.aborted) setError((e as Error).message);
      }
    }, 200);
    return () => {
      clearTimeout(timer);
      stop.abort();
    };
  }, [body, bad, run.run_id]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await confirm({ draft: JSON.parse(body), asking_price: amount, price_currency: amount === null ? null : priceCurrency });
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  const edit = (change: Partial<typeof about>) => setAbout({ ...about, ...change });
  const result = checked?.financials;
  const rate = result?.flags.find((f) => f.startsWith(`Converted from ${about.currency} `));
  const problems = [...new Set([...warnings, ...(checked?.warnings ?? [])])];

  return (
    <form onSubmit={submit} className="mx-auto max-w-4xl space-y-6 pb-24">
      <header className="animate-rise">
        <Link href="/" className="text-[13px] text-soft hover:text-ink">← All runs</Link>
        <div className="mt-4 flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-3xl font-semibold tracking-[-0.035em] sm:text-4xl">{typed ? "Tell us about the company" : "Check the numbers"}</h1>
            <p className="mt-2 max-w-xl text-sm text-soft">
              {typed
                ? "Only sales are required. Profit, last year's sales, debt and cash make the value much better, so fill in what you know and leave the rest empty."
                : "AI copied these from your PDF. Compare them with the page they came from and fix anything wrong. The valuation uses exactly what you confirm."}
            </p>
          </div>
          {!typed && <a className="btn" href={documentUrl(run.run_id)} target="_blank" rel="noopener noreferrer">Open PDF</a>}
        </div>
      </header>

      {problems.length > 0 && (
        <ul className="animate-rise space-y-1.5 rounded-lg border border-warn/30 bg-warn/10 px-4 py-3 text-sm text-warn">
          {problems.map((w) => <li key={w}>{w}.</li>)}
        </ul>
      )}

      <Section title="The company">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name"><input className={FIELD} value={about.company_name} maxLength={200} onChange={(e) => edit({ company_name: e.target.value })} /></Field>
          <Field label="Year ended"><input type="date" className={`${FIELD} [color-scheme:dark]`} value={about.period_end ?? ""} onChange={(e) => edit({ period_end: e.target.value })} /></Field>
          <div className="sm:col-span-2">
            <Field label="What it does" hint="AI uses this to find similar companies">
              <textarea className={`${FIELD} h-24 resize-y py-2.5`} value={about.business_summary} maxLength={2000} onChange={(e) => edit({ business_summary: e.target.value })} />
            </Field>
          </div>
          <Field label="Country">
            <select className={FIELD} value={about.country} onChange={(e) => edit({ country: e.target.value })}>
              <option value="IN">India</option>
              <option value="US">United States</option>
              {!["IN", "US"].includes(read.country) && <option value={read.country}>{read.country}</option>}
            </select>
          </Field>
          <Field label="Shares">
            <select className={FIELD} value={about.is_private ? "private" : "listed"} onChange={(e) => edit({ is_private: e.target.value === "private" })}>
              <option value="private">Private: worth less, because they are hard to sell</option>
              <option value="listed">Traded on a stock exchange</option>
            </select>
          </Field>
        </div>
      </Section>

      <Section title="The figures" note={`${typed ? "For a full year." : "Type them as the PDF prints them."} One wrong unit makes everything 100 times too big or small.`}>
        <div className="mb-6 grid gap-4 sm:grid-cols-2">
          <Field label="Currency" hint={rate ?? (about.currency && !["INR", "USD"].includes(about.currency) ? "Converted to US dollars at the latest rate" : undefined)}>
            <select className={FIELD} value={about.currency ?? ""} onChange={(e) => edit({ currency: (e.target.value || null) as Currency | null })}>
              <option value="">Choose</option>
              {CURRENCIES.map(([code, name]) => <option key={code} value={code}>{name}</option>)}
              {read.currency && !CURRENCIES.some(([code]) => code === read.currency) && <option value={read.currency}>{read.currency}</option>}
            </select>
          </Field>
          <Field label={typed ? "Amounts are in" : "The PDF's amounts are in"}>
            <select className={FIELD} value={about.unit ?? ""} onChange={(e) => edit({ unit: (e.target.value || null) as Unit | null })}>
              <option value="">Choose</option>
              {UNITS.map(([value, name]) => <option key={value} value={value}>{name}</option>)}
            </select>
          </Field>
        </div>

        <div className="space-y-8">
          {GROUPS.map((group) => (
            <div key={group.title}>
              <div className="grid grid-cols-[1fr_1fr] gap-3 border-b border-line pb-2 text-xs text-dim sm:grid-cols-[1.6fr_1fr_1fr]">
                <span className="col-span-2 text-sm font-medium text-ink sm:col-span-1">{group.title}</span>
                <span>Newest year</span>
                <span>{group.rows.some((r) => r.prior) ? "Year before" : ""}</span>
              </div>
              {group.rows.map((row) => {
                const found = sources.filter((s) => row.from.includes(s.field));
                return (
                  <div key={row.now} className="grid grid-cols-2 items-start gap-3 border-b border-line py-3 sm:grid-cols-[1.6fr_1fr_1fr]">
                    <div className="col-span-2 min-w-0 sm:col-span-1">
                      <p className="text-sm">{row.label}</p>
                      {row.hint && <p className="mt-0.5 text-xs text-dim">{row.hint}</p>}
                      {found.map((s, i) => (
                        <a key={i} href={documentUrl(run.run_id, s.page)} target="_blank" rel="noopener noreferrer" className="mt-1 block break-words font-mono text-[11px] text-soft hover:text-ink">
                          <span className="text-info">p. {s.page}</span> {s.text}
                        </a>
                      ))}
                    </div>
                    {[row.now, row.prior].map((name, i) =>
                      name ? (
                        <input
                          key={name}
                          value={text[name]}
                          onChange={(e) => setText({ ...text, [name]: e.target.value })}
                          inputMode="decimal"
                          autoComplete="off"
                          placeholder={typed ? "Not known" : "Not found"}
                          aria-label={`${row.label}, ${i ? "year before" : "newest year"}`}
                          aria-invalid={Number.isNaN(figures[name])}
                          className={`${FIELD} text-right font-mono tabular-nums placeholder:text-[#4a4a4a] aria-invalid:border-bad`}
                        />
                      ) : (
                        <span key={i} />
                      ),
                    )}
                  </div>
                );
              })}
            </div>
          ))}
        </div>

        <dl className="mt-6 grid grid-cols-2 gap-4 rounded-lg border border-line bg-black p-4 text-sm sm:grid-cols-4" aria-live="polite">
          {[
            ["Revenue", money(result?.revenue, result?.currency)],
            ["EBITDA", money(result?.ebitda, result?.currency)],
            ["Free cash flow", money(result?.fcf, result?.currency)],
            ["Tax rate", pct(result?.tax_rate)],
          ].map(([label, value]) => (
            <div key={label}>
              <dt className="text-xs text-dim">{label}</dt>
              <dd className="mt-1 font-mono tabular-nums">{value}</dd>
            </div>
          ))}
        </dl>
      </Section>

      <Section title="Asking price" note="For all the shares. Optional, and it never affects the valuation.">
        {price_mentions.length > 0 && (
          <div className="mb-4 text-sm text-soft">
            <p>The PDF mentions a price. It was hidden from the AI:</p>
            {price_mentions.map((m) => <p key={m} className="mt-1 border-l-2 border-edge pl-3 text-ink">{m}</p>)}
          </div>
        )}
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Price" hint={badPrice ? "Type a number above zero" : amount ? `That is ${money(amount, priceCurrency)}` : undefined}>
            <input className={`${FIELD} font-mono`} value={price} inputMode="decimal" autoComplete="off" placeholder="None" aria-invalid={badPrice} onChange={(e) => setPrice(e.target.value)} />
          </Field>
          <Field label="In">
            <select className={FIELD} value={priceCurrency} onChange={(e) => setChosen(e.target.value as Currency)}>
              {[...new Set(["INR", "USD", about.currency, priceCurrency])].map((c) => c && <option key={c} value={c}>{priceUnit(c)}</option>)}
            </select>
          </Field>
        </div>
      </Section>

      {(error || bad || !!checked?.errors.length) && (
        <ErrorNote>{error || (bad ? "Some figures aren't numbers." : `${checked!.errors.join(". ")}.`)}</ErrorNote>
      )}
      <div className="flex flex-wrap gap-3">
        <button className="btn btn-main" disabled={busy || bad || badPrice || !checked || checked.errors.length > 0}>
          {busy && <Spinner />}The numbers are right, continue
        </button>
        {cancel && <button type="button" className="btn" onClick={cancel} disabled={busy}>Cancel</button>}
      </div>
    </form>
  );
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1.5 block text-[13px] text-soft">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-xs text-dim">{hint}</span>}
    </label>
  );
}
