import { money, type Currency, type Range } from "@/lib/api";

/** One line from zero that shows how the fair value, the asking price and the stock market compare. */
export default function PriceScale({
  fair,
  currency,
  price,
  priceNote,
  market,
  marketNote,
}: {
  fair: Range | null;
  currency: Currency;
  price: number | null;
  priceNote: string;
  market: number | null;
  marketNote: string;
}) {
  const max = Math.max(fair?.high ?? 0, price ?? 0, market ?? 0) * 1.05 || 1;
  const at = (v: number) => `${Math.min(100, Math.max(0, (v / max) * 100))}%`;
  const rows = [
    { name: "Fair value", value: fair ? money(fair.mid, currency) : "–", note: fair ? `Range ${money(fair.low, currency)} to ${money(fair.high, currency)}` : "Can't be valued reliably", mark: <i className="block h-3.5 w-1.5 rounded-full bg-info" />, main: true },
    { name: "Asking price", value: price === null ? "None given" : money(price, currency), note: priceNote, mark: <i className="block size-2.5 rotate-45 rounded-[2px] bg-ink" />, main: false },
    ...(market === null ? [] : [{ name: "Stock market", value: money(market, currency), note: marketNote, mark: <i className="block size-3 rounded-full border-2 border-soft" />, main: false }]),
  ];
  return (
    <div className="self-center">
      <div className="relative h-14" aria-hidden>
        <div className="absolute inset-x-0 top-1/2 h-px bg-edge" />
        {fair && (
          <>
            <div className="absolute top-1/2 h-4 -translate-y-1/2 rounded-full border border-info/50 bg-info/25 transition-all duration-300" style={{ left: at(fair.low), right: `calc(100% - ${at(fair.high)})` }} />
            <div className="absolute top-1/2 h-7 w-1.5 -translate-1/2 rounded-full bg-info ring-2 ring-panel transition-all duration-300" style={{ left: at(fair.mid) }} />
          </>
        )}
        {/* The price sits above the line and the market below it, so neither hides the other. */}
        {market !== null && <div className="absolute top-[88%] size-3 -translate-1/2 rounded-full border-2 border-soft bg-panel" style={{ left: at(market) }} />}
        {price !== null && <div className="absolute top-[12%] size-3 -translate-1/2 rotate-45 rounded-[2px] bg-ink" style={{ left: at(price) }} />}
      </div>
      <dl className="mt-3 divide-y divide-line">
        {rows.map((r) => (
          <div key={r.name} className="grid grid-cols-[14px_1fr_auto] items-center gap-x-3 py-3">
            <span className="flex justify-center" aria-hidden>{r.mark}</span>
            <dt className="text-sm text-soft">{r.name}</dt>
            <dd className="text-right">
              <span className={`tabular-nums ${r.main ? "text-2xl font-semibold tracking-[-0.03em]" : "text-base font-medium"}`}>{r.value}</span>
              {r.note && <span className="block text-xs text-dim">{r.note}</span>}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
