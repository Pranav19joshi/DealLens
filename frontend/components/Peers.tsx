"use client";

import { Section } from "@/components/ui";
import { pct, times, type Run } from "@/lib/api";

const hidden = (flag: string) => flag.startsWith("Prior-year figures");

export default function Peers({ run, excluded, onChange }: { run: Run; excluded: string[]; onChange: (excluded: string[]) => void }) {
  const { selected, excluded: rejected, primary_multiple } = run.peers!;
  const fin = run.financials!;
  const byEbitda = primary_multiple === "ev_ebitda";
  const expected = fin.expected_growth != null;
  const used = selected.filter((p) => !excluded.includes(p.ticker)).length;
  // Runs saved before peers had kinds show no labels.
  const kind = (p: (typeof selected)[number]) => [p.business && (p.business === "same" ? "Same business" : "Close business"), p.similar_size && "Similar size"].filter((k) => !!k) as string[];
  const multiple = (p: (typeof selected)[number]) => (byEbitda ? p.ev_ebitda : p.ev_revenue);
  const top = Math.max(...selected.map((p) => (p.by_sales ? 0 : multiple(p) ?? 0)), 0.01);
  const toggle = (ticker: string) => onChange(excluded.includes(ticker) ? excluded.filter((t) => t !== ticker) : [...excluded, ticker]);

  return (
    <Section
      title="What investors pay for similar companies"
      note={`Using ${used} of ${selected.length}. Untick one that doesn't fit.${used < 4 ? " Fewer than 4 needs a manual review." : ""}`}
    >
      <div className="-mx-5 overflow-x-auto px-5 sm:-mx-6 sm:px-6">
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-dim">
            <tr className="border-b border-line">
              <th className="w-9 pb-2.5"><span className="sr-only">Use</span></th>
              <th className="pb-2.5 font-normal">Company</th>
              <th className="pb-2.5 pl-6 text-right font-normal whitespace-nowrap" title={byEbitda ? "Company value divided by yearly EBITDA" : "Company value divided by yearly sales"}>
                {byEbitda ? "Value / EBITDA" : "Value / sales"}
              </th>
              <th className="hidden sm:table-cell pb-2.5 pl-6 text-right font-normal whitespace-nowrap" title={expected ? "Analysts' average forecast for the next 12 months" : "Sales growth last year"}>{expected ? "Expected growth" : "Growth"}</th>
              <th className="hidden sm:table-cell pb-2.5 pl-6 text-right font-normal whitespace-nowrap">EBITDA margin</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            <tr className="text-soft">
              <td />
              <td className="py-3">{run.deal!.company_name} <span className="text-dim">(this company)</span></td>
              <td className="pl-6 text-right font-mono tabular-nums">–</td>
              <td className="hidden sm:table-cell pl-6 text-right font-mono tabular-nums">{pct(expected ? fin.expected_growth : fin.revenue_prior ? fin.revenue / fin.revenue_prior - 1 : null)}</td>
              <td className="hidden sm:table-cell pl-6 text-right font-mono tabular-nums">{pct(fin.ebitda === null ? null : fin.ebitda / fin.revenue)}</td>
            </tr>
            {selected.map((p) => {
              const on = !excluded.includes(p.ticker);
              const flags = p.flags.filter((f) => !hidden(f));
              return (
                <tr key={p.ticker} className={`transition-opacity ${on ? "" : "opacity-40"}`}>
                  <td className="py-4 align-top"><input type="checkbox" checked={on} onChange={() => toggle(p.ticker)} aria-label={`Use ${p.name}`} className="mt-0.5" /></td>
                  <td className="py-4 pr-4">
                    <p className="flex flex-wrap items-center gap-x-2 gap-y-1 font-medium">
                      {p.name} <span className="font-mono text-xs font-normal text-dim">{p.ticker}</span>
                      {kind(p).map((k) => <span key={k} className="rounded border border-line px-1.5 text-[11px] leading-[18px] font-normal text-soft">{k}</span>)}
                    </p>
                    <p className="mt-1 max-w-xl text-[13px] text-soft">{p.why_similar}</p>
                    {flags.length > 0 && (
                      <details className="mt-1 text-xs text-dim">
                        <summary className="w-fit hover:text-ink">{flags.length} {flags.length === 1 ? "note" : "notes"} on its figures</summary>
                        {flags.map((f) => <p key={f} className="mt-1 pl-3">{f}</p>)}
                      </details>
                    )}
                  </td>
                  <td className="py-4 pl-6 align-top">
                    <div className="flex items-center justify-end gap-3">
                      <span className="hidden h-1.5 w-24 overflow-hidden rounded-full bg-raised lg:block" aria-hidden>
                        <span className="block h-full rounded-full bg-info" style={{ width: `${p.by_sales ? 0 : ((multiple(p) ?? 0) / top) * 100}%` }} />
                      </span>
                      {p.by_sales
                        ? <span className="text-right font-mono whitespace-nowrap tabular-nums" title="It has little or no profit, so its value is compared with its sales">{times(p.ev_revenue)} sales</span>
                        : <span className="w-12 text-right font-mono tabular-nums">{times(multiple(p))}</span>}
                    </div>
                  </td>
                  <td className="hidden sm:table-cell py-4 pl-6 text-right align-top font-mono tabular-nums">{pct(expected ? p.expected_growth : p.growth)}</td>
                  <td className="hidden sm:table-cell py-4 pl-6 text-right align-top font-mono tabular-nums">{pct(p.ebitda_margin)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {rejected.length > 0 && (
        <details className="mt-4 text-sm">
          <summary className="w-fit text-[13px] text-soft hover:text-ink">{rejected.length} suggested but not used</summary>
          <ul className="mt-3 space-y-1.5 text-[13px] text-soft">
            {rejected.map((r) => (
              <li key={r.ticker}><span className="font-mono text-xs text-ink">{r.ticker}</span> {r.reason}</li>
            ))}
          </ul>
        </details>
      )}
    </Section>
  );
}
