"use client";

import { Section } from "@/components/ui";
import { money, pct, times, type Currency, type Overrides, type Run, type Valuation } from "@/lib/api";

type Key = "growth" | "discount_rate" | "terminal_growth" | "ebit_margin";

export default function DcfLab({
  run,
  valuation,
  draft,
  base,
  onChange,
}: {
  run: Run;
  valuation: Valuation;
  draft: Overrides;
  base: NonNullable<Run["base"]>;
  onChange: (change: Partial<Overrides>) => void;
}) {
  const currency = run.deal!.currency;
  if (base.growth === null || base.discount_rate === null || base.terminal_growth === null || base.ebit_margin === null) {
    return (
      <Section title="Future cash (DCF)">
        <p className="text-sm text-soft">
          This method was skipped. {run.valuation!.warnings.find((w) => w.startsWith("DCF skipped"))}
        </p>
      </Section>
    );
  }
  const last = (valuation.dcf ?? run.valuation!.dcf)?.years.length ?? 10;
  const basis = run.valuation!.dcf?.growth_basis === "expected" ? "Starts at analysts' forecast" : "Starts at last year's growth";
  const sliders: { key: Key; label: string; hint: string; min: number; max: number }[] = [
    { key: "growth", label: "Growth next year", hint: `${basis} (25% at most), slows to long-term growth by year ${last}`, min: -0.1, max: 0.25 },
    { key: "ebit_margin", label: "Profit margin", hint: "Operating profit from each unit of sales", min: 0.01, max: Math.min(0.9, Math.max(0.2, base.ebit_margin * 2)) },
    { key: "discount_rate", label: "Discount rate", hint: "Higher means future money is worth less today", min: Math.max(0.03, base.discount_rate - 0.05), max: Math.min(0.3, base.discount_rate + 0.05) },
    { key: "terminal_growth", label: "Long-term growth", hint: `Growth every year after year ${last}`, min: 0, max: Math.min(0.08, base.risk_free) },
  ];
  const dcf = valuation.dcf;
  const skipped = valuation.warnings.find((w) => w.startsWith("DCF skipped"));

  return (
    <Section title="Future cash (DCF)" note="What the company's future cash is worth today. Drag a slider to try your own view.">
      <div className="grid gap-10 lg:grid-cols-2">
        <div className="space-y-6">
          {sliders.map(({ key, label, hint, min, max }) => {
            const start = base[key]!;
            const value = draft[key] ?? start;
            const changed = draft[key] !== null;
            const lo = Math.min(min, value);
            const hi = Math.max(max, value);
            return (
              <div key={key}>
                <div className="flex items-baseline justify-between gap-3">
                  <label htmlFor={key} className="text-sm">{label}</label>
                  <span className="flex items-baseline gap-2.5 font-mono text-sm tabular-nums">
                    {changed && (
                      <button className="text-xs text-dim hover:text-ink" onClick={() => onChange({ [key]: null })} aria-label={`Reset ${label}`}>
                        was {pct(start)}
                      </button>
                    )}
                    {pct(value)}
                  </span>
                </div>
                <input
                  id={key}
                  type="range"
                  min={lo}
                  max={hi}
                  step={0.001}
                  value={value}
                  aria-valuetext={pct(value)}
                  aria-describedby={`${key}-hint`}
                  onChange={(e) => onChange({ [key]: Number(e.target.value) })}
                  className="mt-1.5"
                  style={{ "--fill": `${((value - lo) / (hi - lo)) * 100}%` } as React.CSSProperties}
                />
                <p id={`${key}-hint`} className="text-xs text-dim">{hint}</p>
              </div>
            );
          })}
        </div>

        {dcf ? (
          <div className="flex flex-col">
            <div className="flex items-baseline justify-between gap-3">
              <p className="text-sm text-soft">Free cash each year, next {dcf.years.length} years</p>
              <p className="text-sm">
                <span className="text-soft">Value </span>
                <span className="font-semibold tabular-nums">{money(dcf.equity.mid, currency)}</span>
              </p>
            </div>
            <CashChart years={dcf.years} currency={currency} />
            <p className="mt-4 text-xs text-dim">{pct(dcf.terminal_value_share, 0)} of this value comes from the years after year {last}.{dcf.exit_multiple ? ` Half of that part assumes a sale at ${times(dcf.exit_multiple)} EBITDA, a bit below what similar companies cost today.` : ""}</p>
          </div>
        ) : (
          <p className="self-center rounded-lg border border-warn/30 bg-warn/10 px-4 py-3 text-sm text-warn">
            {skipped ?? "This method can't be used with these settings."}
          </p>
        )}
      </div>
    </Section>
  );
}

/** With many years only the first and last get a label; the rest show on hover. */
function CashChart({ years, currency }: { years: NonNullable<Valuation["dcf"]>["years"]; currency: Currency }) {
  const top = Math.max(0, ...years.map((y) => y.fcff));
  const bottom = Math.min(0, ...years.map((y) => y.fcff));
  const many = years.length > 5;
  const size = (v: number) => (Math.abs(v) / (top - bottom || 1)) * 100;
  return (
    <div className={`mt-6 flex flex-1 items-stretch ${many ? "gap-1" : "gap-3"}`} role="img" aria-label={years.map((y) => `Year ${y.year}: ${money(y.fcff, currency)}`).join(", ")}>
      {years.map((y, i) => (
        <div key={y.year} className="group relative flex min-h-56 flex-1 flex-col text-center">
          <div className="relative mt-6 flex-1">
            <div
              className={`absolute left-1/2 w-6 max-w-[70%] -translate-x-1/2 transition-all duration-300 group-hover:opacity-75 ${y.fcff < 0 ? "rounded-b bg-bad" : "rounded-t bg-info"}`}
              style={y.fcff < 0 ? { top: `${size(top)}%`, height: `${size(y.fcff)}%` } : { bottom: `${size(bottom)}%`, height: `${size(y.fcff)}%` }}
            />
            <span
              className="absolute left-1/2 -translate-x-1/2 text-[11px] whitespace-nowrap text-soft tabular-nums transition-all duration-300"
              style={{ bottom: `calc(${size(bottom) + (y.fcff > 0 ? size(y.fcff) : 0)}% + 5px)` }}
            >
              {(!many || i === 0 || i === years.length - 1) && money(y.fcff, currency)}
            </span>
            <div className="absolute inset-x-[-6px] h-px bg-edge" style={{ bottom: `${size(bottom)}%` }} />
          </div>
          <span className="mt-2 text-xs text-dim">{many ? y.year : `Year ${y.year}`}</span>
          <div className="pointer-events-none absolute top-0 left-1/2 z-10 hidden -translate-x-1/2 rounded-lg border border-edge bg-raised px-3 py-2 text-left text-xs whitespace-nowrap shadow-xl shadow-black group-hover:block">
            <p><span className="text-soft">Free cash</span> {money(y.fcff, currency)}</p>
            <p><span className="text-soft">Sales</span> {money(y.revenue, currency)}</p>
            <p><span className="text-soft">Growth</span> {pct(y.growth)}</p>
          </div>
        </div>
      ))}
    </div>
  );
}
