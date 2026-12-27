"use client";

import { useState } from "react";
import { money, pct, type Currency, type Range, type Valuation } from "@/lib/api";

/** Round axis steps: 1, 2 or 5 times a power of ten. */
function ticksFor(max: number): number[] {
  const rough = max / 4;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].map((m) => m * power).find((s) => s >= rough)!;
  const ticks = [];
  for (let t = 0; t <= max; t += step) ticks.push(t);
  return ticks;
}

export default function ValueChart({ valuation, price, currency }: { valuation: Valuation; price: number | null; currency: Currency }) {
  const [hover, setHover] = useState<string | null>(null);
  // How much each method counts. Sometimes only the learned prices can be used, such as with very heavy debt.
  const { comps_weight, learned_weight } = valuation.assumptions.settings.blend;
  const only = !!valuation.blended && valuation.blended.mid === valuation.ml_model?.mid;
  const learned = only ? 1 : (valuation.ml_model?.mid ?? 0) > 0 ? learned_weight ?? 0 : 0;
  const comps = valuation.comps ? (valuation.dcf ? comps_weight : 1) : 0;
  const weights: Record<string, number> = { "Similar companies": comps * (1 - learned), "Future cash (DCF)": (1 - comps) * (1 - learned), "Learned prices": learned };
  const rows = (
    [
      ["Similar companies", valuation.comps?.equity, false],
      ["Future cash (DCF)", valuation.dcf?.equity, false],
      ["Learned prices", valuation.ml_model, false],
      ["Fair value", valuation.blended, true],
    ] as [string, Range | null | undefined, boolean][]
  ).filter((r): r is [string, Range, boolean] => !!r[1]);
  if (!rows.length) return <p className="text-sm text-soft">There isn&apos;t enough data to value this company.</p>;

  const low = Math.min(0, ...rows.map((r) => r[1].low));
  const max = Math.max(price ?? 0, ...rows.map((r) => r[1].high)) * 1.06;
  const at = (v: number) => ((v - low) / (max - low)) * 100;
  const x = price === null ? 0 : at(price);

  return (
    <div>
      <div className="grid grid-cols-1 gap-x-6 sm:grid-cols-[150px_1fr]">
        <div className="hidden sm:block" />
        <div className="relative h-7">
          {price !== null && (
            <span
              className="absolute top-0 whitespace-nowrap text-xs text-soft"
              style={{ left: `${x}%`, transform: `translateX(${x > 80 ? "-100%" : x < 20 ? "0" : "-50%"})` }}
            >
              Asking price {money(price, currency)}
            </span>
          )}
        </div>
      </div>

      <div className="relative">
        {/* Grid and price line sit behind every row, in the same column as the bars. */}
        <div className="pointer-events-none absolute inset-0 grid grid-cols-1 gap-x-6 sm:grid-cols-[150px_1fr]">
          <div className="hidden sm:block" />
          <div className="relative">
            {ticksFor(max).map((t) => (
              <span key={t} className="absolute inset-y-0 w-px bg-line" style={{ left: `${at(t)}%` }} />
            ))}
          </div>
        </div>

        {rows.map(([label, r, main]) => (
          <div
            key={label}
            tabIndex={0}
            onMouseEnter={() => setHover(label)}
            onMouseLeave={() => setHover(null)}
            onFocus={() => setHover(label)}
            onBlur={() => setHover(null)}
            aria-label={`${label}: ${money(r.low, currency)} low, ${money(r.mid, currency)} middle, ${money(r.high, currency)} high`}
            className="grid grid-cols-1 items-center gap-x-6 rounded-md py-3 sm:grid-cols-[150px_1fr]"
          >
            <span className={`relative z-[1] w-fit bg-panel pr-2 text-sm ${main ? "font-medium text-ink" : "text-soft"}`}>
              {label}
              {valuation.blended && <span className="block text-xs font-normal text-dim">{main ? "All of them, mixed" : weights[label] ? `Counts for ${pct(weights[label], 0)}` : "Not counted"}</span>}
            </span>
            <div className="relative h-11">
              <div
                className={`absolute top-6 h-3 rounded transition-all duration-300 ${main ? "bg-info" : "bg-[#5c5c5c]"} ${hover && hover !== label ? "opacity-50" : ""}`}
                style={{ left: `${at(r.low)}%`, width: `${at(r.high) - at(r.low)}%` }}
              />
              <div
                className="absolute top-[22px] h-4 w-1.5 -translate-x-1/2 rounded-full bg-ink ring-2 ring-panel transition-all duration-300"
                style={{ left: `${at(r.mid)}%` }}
              />
              <span
                className={`absolute top-0 z-[1] -translate-x-1/2 bg-panel px-1.5 text-xs whitespace-nowrap tabular-nums transition-all duration-300 ${main ? "font-semibold text-ink" : "text-soft"}`}
                style={{ left: `clamp(32px, ${at(r.mid)}%, calc(100% - 32px))` }}
              >
                {money(r.mid, currency)}
              </span>
              {hover === label && (
                <div
                  className="pointer-events-none absolute top-11 z-10 -translate-x-1/2 rounded-lg border border-edge bg-raised px-3 py-2 text-xs whitespace-nowrap shadow-xl shadow-black"
                  style={{ left: `clamp(110px, ${at(r.mid)}%, calc(100% - 110px))` }}
                >
                  <span className="text-soft">Low</span> {money(r.low, currency)}
                  <span className="ml-3 text-soft">High</span> {money(r.high, currency)}
                </div>
              )}
            </div>
          </div>
        ))}

        {price !== null && (
          <div className="pointer-events-none absolute inset-0 -top-1 grid grid-cols-1 gap-x-6 sm:grid-cols-[150px_1fr]">
            <div className="hidden sm:block" />
            <div className="relative">
              <span
                className="absolute inset-y-0 w-[1.5px] -translate-x-1/2"
                style={{ left: `${x}%`, background: "repeating-linear-gradient(#a1a1a1 0 6px, transparent 6px 10px)" }}
              />
            </div>
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 gap-x-6 sm:grid-cols-[150px_1fr]" aria-hidden>
        <div className="hidden sm:block" />
        <div className="relative mt-2 h-5 text-xs text-dim tabular-nums">
          {ticksFor(max).map((t) => (
            <span key={t} className={`absolute whitespace-nowrap ${t === 0 ? "" : "-translate-x-1/2"}`} style={{ left: `${at(t)}%` }}>
              {t === 0 ? "0" : money(t, currency)}
            </span>
          ))}
        </div>
      </div>

      <details className="mt-5 text-sm">
        <summary className="w-fit text-[13px] text-soft hover:text-ink">Show as a table</summary>
        <table className="mt-3 w-full text-left tabular-nums">
          <thead className="text-xs text-dim">
            <tr><th className="py-2 font-normal">Method</th><th className="font-normal">Low</th><th className="font-normal">Middle</th><th className="font-normal">High</th></tr>
          </thead>
          <tbody className="divide-y divide-line border-t border-line">
            {rows.map(([label, r]) => (
              <tr key={label}>
                <td className="py-2 text-soft">{label}</td><td>{money(r.low, currency)}</td><td>{money(r.mid, currency)}</td><td>{money(r.high, currency)}</td>
              </tr>
            ))}
            {price !== null && <tr><td className="py-2 text-soft">Asking price</td><td /><td>{money(price, currency)}</td><td /></tr>}
          </tbody>
        </table>
      </details>
    </div>
  );
}
