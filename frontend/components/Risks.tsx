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

export default function Risks({ risks, currency, runId }: { risks: NonNullable<Run["risks"]>; currency: Currency; runId: string }) {
  // Older runs didn't save how many news items were read.
  const news = risks.news_count > 0 || risks.qual_flags.length > 0;
  const empty = !risks.quant_flags.length && !risks.qual_flags.length;
  return (
    <Section title="Risks" note={`Overall ${risks.risk_tier}. ${risks.filing ? `Based on ratios, news and the ${risks.filing}.` : risks.passage_count ? "Based on ratios and parts of the PDF." : news ? "Based on ratios and news headlines, not company filings." : "Based on ratios only."}`}>
      {empty && <p className="text-sm text-soft">Nothing was found in what was checked. That doesn&apos;t mean there are no risks.</p>}
      <div className="grid gap-4 md:grid-cols-2">
        {risks.quant_flags.map((f) => (
          <article key={f.metric} className="rounded-lg border border-line bg-black p-5">
            <Badge tone={TONE[f.severity]}>{NAME[f.severity]}</Badge>
            <h3 className="mt-3 text-sm font-medium">{f.metric}</h3>
            <p className="mt-1 text-sm text-soft">{ratio(f.metric, f.value, currency)}</p>
          </article>
        ))}
        {risks.qual_flags.map((f, i) => (
          <article key={i} className={`flex flex-col rounded-lg border bg-black p-5 ${f.verified ? "border-line" : "border-dashed border-edge"}`}>
            <div className="flex flex-wrap gap-2">
              <Badge tone={f.verified ? TONE[f.severity] : "none"}>{NAME[f.severity]}</Badge>
              {!f.verified && <Badge>Unverified, not counted</Badge>}
            </div>
            <h3 className="mt-3 text-sm font-medium">{f.summary}</h3>
            <blockquote className="my-3 border-l-2 border-edge pl-3 text-[13px] break-words text-soft">“{f.quote}”</blockquote>
            <div className="mt-auto"><Source text={f.source} runId={runId} /></div>
          </article>
        ))}
      </div>
      {risks.protections.length > 0 && (
        <div className="mt-6">
          <h3 className="text-sm font-medium">Deal terms to ask for</h3>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-soft marker:text-dim">
            {risks.protections.map((p) => <li key={p}>{p}</li>)}
          </ul>
        </div>
      )}
      {risks.notes.length > 0 && <p className="mt-6 text-xs leading-relaxed text-dim">{risks.notes.join(". ")}.</p>}
    </Section>
  );
}
