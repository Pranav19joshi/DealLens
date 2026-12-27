import { Badge, Section } from "@/components/ui";
import { documentUrl, money, type Currency, type Run, type Severity, type Tone } from "@/lib/api";

const TONE: Record<Severity, Tone> = { high: "bad", medium: "warn", low: "none" };
const NAME: Record<Severity, string> = { high: "High", medium: "Medium", low: "Low" };

function ratio(metric: string, value: number | null, currency: Currency) {
  if (value === null) return "Debt, but no positive EBITDA to pay it";
  if (metric === "Net loss") return money(value, currency);
  if (metric === "EBITDA margin drop") return `${(value * 100).toFixed(1)} points in a year`;
  return `${value.toFixed(1)}x`;
}

/** Sources look like "Reuters, 2026-08-20, https://...". Only web links become links. */
function Source({ text, runId }: { text: string; runId: string }) {
  const page = text.match(/^Company document, page (\d+)$/)?.[1];
  const url = page ? documentUrl(runId, +page) : text.match(/https?:\/\/\S+$/)?.[0];
  const label = text.replace(/,?\s*(https?:\/\/\S+)?$/, "").replace(", ", " · ");
  return url ? (
    <a href={url} target="_blank" rel="noopener noreferrer" className="text-[13px] text-soft underline decoration-edge underline-offset-4 hover:text-ink">
      {label} ↗
    </a>
  ) : (
    <span className="text-[13px] text-dim">{label}</span>
  );
}

const Level = ({ severity, muted }: { severity: Severity; muted?: boolean }) => (
  <span className="w-[74px] shrink-0"><Badge tone={muted ? "none" : TONE[severity]}>{NAME[severity]}</Badge></span>
);

export default function Risks({ risks, currency, runId }: { risks: NonNullable<Run["risks"]>; currency: Currency; runId: string }) {
  // Older runs didn't save how many news items were read.
  const news = risks.news_count > 0 || risks.qual_flags.length > 0;
  const empty = !risks.quant_flags.length && !risks.qual_flags.length;
  return (
    <Section title="Risks" note={`Overall ${risks.risk_tier}. ${risks.filing ? `Based on ratios, news and the ${risks.filing}.` : risks.passage_count ? "Based on ratios and parts of the PDF." : news ? "Based on ratios and news headlines, not company filings." : "Based on ratios only."}`}>
      {empty && <p className="text-sm text-soft">Nothing was found in what was checked. That doesn&apos;t mean there are no risks.</p>}
      <div className={risks.protections.length > 0 ? "grid gap-10 lg:grid-cols-[1fr_280px]" : ""}>
        <div className="space-y-9">
          {risks.quant_flags.length > 0 && (
            <div>
              <h3 className="text-[13px] text-soft">In the figures</h3>
              <dl className="mt-3 grid gap-x-8 sm:grid-cols-2">
                {risks.quant_flags.map((f) => (
                  <div key={f.metric} className="flex items-center gap-3 border-t border-line py-3 text-sm">
                    <Level severity={f.severity} />
                    <dt className="flex-1">{f.metric}</dt>
                    <dd className="text-right font-medium tabular-nums">{ratio(f.metric, f.value, currency)}</dd>
                  </div>
                ))}
              </dl>
            </div>
          )}
          {risks.qual_flags.length > 0 && (
            <div>
              <h3 className="text-[13px] text-soft">{risks.passage_count && !risks.filing ? "In the PDF" : risks.filing ? "In the news and the filing" : "In the news"}</h3>
              <ul className="mt-3">
                {risks.qual_flags.map((f, i) => (
                  <li key={i} className={`flex gap-3 border-t border-line py-4 ${f.verified ? "" : "opacity-70"}`}>
                    <Level severity={f.severity} muted={!f.verified} />
                    <div className="min-w-0">
                      <h4 className="text-sm font-medium">{f.summary}</h4>
                      {!f.verified && <p className="mt-1 text-xs text-dim">Unverified, so it isn&apos;t counted</p>}
                      <blockquote className="mt-1.5 max-w-2xl text-[13px] leading-relaxed break-words text-soft">“{f.quote}”</blockquote>
                      <div className="mt-1.5"><Source text={f.source} runId={runId} /></div>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
        {risks.protections.length > 0 && (
          <aside className="h-fit rounded-lg bg-raised p-5">
            <h3 className="text-sm font-medium">Deal terms to ask for</h3>
            <ul className="mt-3 list-disc space-y-2 pl-4 text-[13px] leading-relaxed text-soft marker:text-dim">
              {risks.protections.map((p) => <li key={p}>{p}</li>)}
            </ul>
          </aside>
        )}
      </div>
      {risks.notes.length > 0 && <p className="mt-6 text-xs leading-relaxed text-dim">{risks.notes.join(". ")}.</p>}
    </Section>
  );
}
