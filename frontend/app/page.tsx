"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Badge, ErrorNote, Spinner } from "@/components/ui";
import { call, money, verdictTone, type Currency, type RunRow } from "@/lib/api";

const EXAMPLES = ["TCS.NS", "INFY.NS", "MSFT", "NKE"];
const SHOWN = 5;

export default function Home() {
  const router = useRouter();
  const [mode, setMode] = useState<"ticker" | "pdf">("ticker");
  const [ticker, setTicker] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [over, setOver] = useState(false);
  const [price, setPrice] = useState("");
  const [chosen, setChosen] = useState<Currency | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [runs, setRuns] = useState<RunRow[] | null>(null);
  const [all, setAll] = useState(false);

  // Runs that stopped early stay out of the way until you ask for all of them.
  const useful = runs?.filter((r) => r.state !== "failed" && r.state !== "incomplete").slice(0, SHOWN);

  // Follows the ticker until you pick one yourself.
  const currency: Currency = chosen ?? (mode === "pdf" || /\.(NS|BO)$/i.test(ticker.trim()) ? "INR" : "USD");
  const amount = price.trim() === "" ? null : Number(price.replace(/,/g, ""));
  const badPrice = amount !== null && !(amount > 0);

  useEffect(() => {
    call<RunRow[]>("/runs").then(setRuns, (e: Error) => {
      setRuns([]);
      setError(e.message);
    });
  }, []);

  async function start(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      let body: unknown = { ticker, asking_price: amount, price_currency: amount === null ? null : currency };
      if (mode === "pdf") {
        const form = new FormData();
        form.append("file", file!);
        if (amount !== null) {
          form.append("asking_price", String(amount));
          form.append("price_currency", currency);
        }
        body = form;
      }
      const { run_id } = await call<{ run_id: string }>(mode === "pdf" ? "/runs/pdf" : "/runs", body);
      router.push(`/run/?id=${encodeURIComponent(run_id)}`);
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  async function typeFigures() {
    setBusy(true);
    setError("");
    try {
      const { run_id } = await call<{ run_id: string }>("/runs/typed", {});
      router.push(`/run/?id=${encodeURIComponent(run_id)}`);
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  function choose(picked: File | undefined) {
    if (!picked) return;
    const ok = picked.type === "application/pdf" || /\.pdf$/i.test(picked.name);
    setError(ok ? "" : "Choose a PDF file.");
    if (ok) setFile(picked);
  }

  return (
    <div className="relative">
      <div className="grid-bg pointer-events-none absolute inset-x-0 top-0 h-[640px]" />
      <div className="glow pointer-events-none absolute inset-x-0 top-0 h-[640px]" />

      <section className="relative mx-auto max-w-2xl px-5 pt-20 pb-16 text-center sm:pt-28">
        <h1 className="animate-rise text-4xl font-semibold tracking-[-0.04em] text-balance sm:text-6xl">
          What is this company really worth?
        </h1>
        <p className="mx-auto mt-5 max-w-lg animate-rise text-base text-soft text-pretty sm:text-lg" style={{ animationDelay: "60ms" }}>
          Type a ticker or add a company's PDF. Get a fair value, the risks, a verdict on the price and a deal memo.
        </p>

        <form onSubmit={start} className="mt-10 animate-rise text-left" style={{ animationDelay: "120ms" }}>
          <div className="card overflow-hidden shadow-[0_0_80px_-20px_rgb(50_145_255/0.35)] transition-colors focus-within:border-info/60">
            <div className="flex gap-1 border-b border-line px-3 pt-2" role="tablist" aria-label="Where the numbers come from">
              {(["ticker", "pdf"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  role="tab"
                  aria-selected={mode === m}
                  onClick={() => {
                    setMode(m);
                    setError("");
                  }}
                  className={`-mb-px border-b px-3 py-2 text-[13px] transition-colors ${mode === m ? "border-ink text-ink" : "border-transparent text-soft hover:text-ink"}`}
                >
                  {m === "ticker" ? "Listed company" : "Company PDF"}
                </button>
              ))}
            </div>
            {mode === "pdf" ? (
              <label
                onDragOver={(e) => {
                  e.preventDefault();
                  setOver(true);
                }}
                onDragLeave={() => setOver(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setOver(false);
                  choose(e.dataTransfer.files[0]);
                }}
                className={`block cursor-pointer px-5 py-6 text-center transition-colors focus-within:bg-raised hover:bg-raised ${over ? "bg-raised" : ""}`}
              >
                <input type="file" accept="application/pdf,.pdf" className="sr-only" onChange={(e) => choose(e.target.files?.[0])} />
                <span className="block truncate text-base font-medium">{file ? file.name : "Drop a PDF here, or click to choose"}</span>
                <span className="mt-1 block text-[13px] text-dim">
                  {file ? `${(file.size / 1e6).toFixed(1)} MB. Click to choose another` : "An annual report, results or a pitch document with yearly figures"}
                </span>
              </label>
            ) : (
            <label className="block px-5 pt-4">
              <span className="text-xs text-soft">Ticker</span>
              <input
                value={ticker}
                onChange={(e) => setTicker(e.target.value.toUpperCase())}
                placeholder="TCS.NS"
                autoFocus
                required
                maxLength={20}
                spellCheck={false}
                autoComplete="off"
                className="mt-1 w-full bg-transparent pb-4 bare font-mono text-2xl tracking-tight placeholder:text-[#4a4a4a]"
              />
            </label>
            )}
            <div className="flex flex-wrap items-end gap-x-4 gap-y-3 border-t border-line px-5 py-4">
              <label className="min-w-40 flex-1">
                <span className="text-xs text-soft">Asking price for all the shares (optional)</span>
                <input
                  value={price}
                  onChange={(e) => setPrice(e.target.value)}
                  inputMode="decimal"
                  placeholder={currency === "INR" ? "900000" : "40000"}
                  aria-invalid={badPrice}
                  autoComplete="off"
                  className="mt-1 w-full bg-transparent bare font-mono text-base placeholder:text-[#4a4a4a]"
                />
              </label>
              <div className="flex rounded-lg border border-edge p-0.5 text-[13px]" role="group" aria-label="Price unit">
                {(["INR", "USD"] as const).map((c) => (
                  <button
                    key={c}
                    type="button"
                    aria-pressed={currency === c}
                    onClick={() => setChosen(c)}
                    className={`rounded-md px-2.5 py-1 transition-colors ${currency === c ? "bg-ink text-black" : "text-soft hover:text-ink"}`}
                  >
                    {c === "INR" ? "₹ crore" : "$ million"}
                  </button>
                ))}
              </div>
              <button className="btn btn-main" disabled={busy || (mode === "pdf" ? !file : !ticker.trim()) || badPrice}>
                {busy && <Spinner />}
                {busy ? (mode === "pdf" ? "Uploading" : "Starting") : "Analyze"}
              </button>
            </div>
          </div>
          <div className="mt-3 flex min-h-6 flex-wrap items-center gap-2 px-1 text-[13px] text-dim">
            {badPrice ? (
              <span className="text-bad">Type the price as a number above zero.</span>
            ) : amount ? (
              <span>That is {money(amount, currency)} for the whole company.</span>
            ) : mode === "pdf" ? (
              <span>Parts of the text are sent to the AI shown above. Don&apos;t use confidential files with a free AI plan. <button type="button" onClick={typeFigures} disabled={busy} className="text-ink underline underline-offset-4">No PDF? Type the figures</button></span>
            ) : (
              <>
                Try
                {EXAMPLES.map((t) => (
                  <button key={t} type="button" onClick={() => setTicker(t)} className="rounded border border-line px-2 py-0.5 font-mono text-xs text-soft hover:border-edge hover:text-ink">
                    {t}
                  </button>
                ))}
              </>
            )}
          </div>
          {error && (
            <div className="mt-3">
              <ErrorNote>{error}</ErrorNote>
            </div>
          )}
        </form>
      </section>

      <section className="relative mx-auto max-w-4xl px-5 pb-20">
        <h2 className="mb-4 text-lg font-semibold tracking-[-0.02em]">Recent runs</h2>
        <div className="card divide-y divide-line overflow-hidden">
          {runs === null && <div className="flex justify-center p-8 text-soft"><Spinner /></div>}
          {runs?.length === 0 && <p className="p-8 text-center text-sm text-dim">Your runs will show up here.</p>}
          {(all ? runs : useful)?.map((run) => (
            <Link key={run.run_id} prefetch={false} href={`/run/?id=${encodeURIComponent(run.run_id)}`} className="group flex items-center gap-4 px-5 py-3.5 transition-colors hover:bg-raised">
              <span className="flex size-9 shrink-0 items-center justify-center rounded-lg border border-line bg-raised text-sm font-semibold text-soft transition-colors group-hover:border-edge group-hover:text-ink" aria-hidden>
                {(run.company_name ?? run.ticker ?? "?").charAt(0).toUpperCase()}
              </span>
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium">{run.company_name ?? run.ticker}</p>
                <p className="mt-0.5 text-xs text-dim">
                  {run.ticker ?? "PDF"} · {runDate(run.run_id)}
                </p>
              </div>
              <span className="hidden text-right sm:block">
                {run.fair_mid !== null && (
                  <>
                    <span className="block text-sm font-medium tabular-nums">{money(run.fair_mid, run.currency)}</span>
                    <span className="block text-xs text-dim">Fair value</span>
                  </>
                )}
              </span>
              <span className="flex w-40 justify-end">
                {run.state === "complete" ? (
                  <Badge tone={verdictTone(run.verdict)}>{run.verdict}</Badge>
                ) : run.state === "running" ? (
                  <Badge><Spinner className="size-3" /> Running</Badge>
                ) : run.state === "needs_confirmation" ? (
                  <Badge tone="info">Check numbers</Badge>
                ) : (
                  <Badge tone={run.state === "failed" ? "bad" : "none"}>{run.state === "failed" ? "Failed" : "Not finished"}</Badge>
                )}
              </span>
            </Link>
          ))}
          {runs && useful && runs.length > useful.length && (
            <button onClick={() => setAll(!all)} className="w-full py-3 text-[13px] text-soft hover:bg-raised hover:text-ink">
              {all ? "Show only recent runs" : "Show older runs"}
            </button>
          )}
        </div>
      </section>
    </div>
  );
}

/** Run ids start with their time: 20261226-165845-... */
function runDate(id: string) {
  const [, y, mo, d, h, mi] = id.match(/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)/) ?? [];
  if (!y) return "";
  return new Date(+y, +mo - 1, +d, +h, +mi).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
}
