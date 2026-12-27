"use client";

import { useEffect, useState } from "react";
import { ErrorNote, Spinner } from "@/components/ui";
import type { Run, StageState } from "@/lib/api";

const STAGES: [string, string, string][] = [
  ["extract", "Get the numbers", "Statements and prices from Yahoo Finance"],
  ["validate", "Check the numbers", "Looks for figures that don't add up"],
  ["peers", "Find similar companies", "AI suggests them, code checks each one"],
  ["risk", "Look for risks", "Debt, cash, news and US filings"],
  ["valuation", "Work out the value", "Similar companies, future cash and learned prices"],
  ["verdict", "Judge the price", "Compares the price with the fair value"],
  ["memo", "Write the memo", "AI explains, code fills in the numbers"],
];

export default function Progress({ run, send }: { run: Run; send: (action: string) => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const stages = run.status.stages;
  const pdf = !run.request.ticker;
  const about: Record<string, string> = pdf
    ? { extract: "AI copies the figures, code finds each one in the PDF", validate: "You check the figures", risk: "Debt, cash and passages in the PDF" }
    : {};
  const done = STAGES.filter(([key]) => stages[key]?.state === "done").length;
  const waiting = run.state === "running" && !STAGES.some(([key]) => stages[key]?.state === "running") && done === 0;

  async function retry() {
    setBusy(true);
    setError("");
    try {
      await send("retry");
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
  }

  return (
    <div className="mx-auto max-w-xl animate-rise pt-6">
      <p className="font-mono text-sm text-dim">{run.request.ticker ?? run.request.pdf_name}</p>
      <h1 className="mt-1 text-3xl font-semibold tracking-[-0.03em]" aria-live="polite">
        {run.deal?.company_name ?? "Getting started"}
      </h1>
      <p className="mt-2 text-sm text-soft">
        {waiting
          ? "Waiting for another run to finish."
          : run.state === "running"
            ? "You can refresh or close this page. The run keeps going."
            : run.state === "failed"
              ? "The run stopped. Finished steps are saved."
              : "This run was never finished. Finished steps are saved."}
      </p>

      <div className="mt-8 h-1 overflow-hidden rounded-full bg-line" role="progressbar" aria-valuemin={0} aria-valuemax={7} aria-valuenow={done} aria-label="Steps finished">
        <div className="h-full rounded-full bg-ink transition-[width] duration-700" style={{ width: `${(done / STAGES.length) * 100}%` }} />
      </div>

      <ol className="card mt-6 divide-y divide-line">
        {STAGES.map(([key, title, text]) => {
          const stage = stages[key];
          const state = stage?.state ?? "pending";
          return (
            <li key={key} className={`flex items-start gap-4 px-5 py-4 transition-opacity duration-500 ${state === "pending" ? "opacity-45" : ""}`}>
              <Mark state={state} />
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium">{title}</p>
                <p className="mt-0.5 text-[13px] break-words text-soft">{state === "failed" ? <span className="text-bad">{short(stage.error)}</span> : (about[key] ?? text)}</p>
              </div>
              <span className="shrink-0 text-right font-mono text-xs text-dim tabular-nums">
                {state === "running" ? <Clock /> : stage?.seconds != null && `${stage.seconds.toFixed(1)}s`}
                {!!stage?.tokens && <span className="block">{stage.tokens.toLocaleString("en-US")} tokens</span>}
              </span>
            </li>
          );
        })}
      </ol>

      {run.state !== "running" && (
        <div className="mt-6 space-y-3">
          {error && <ErrorNote>{error}</ErrorNote>}
          <button className="btn btn-main" onClick={retry} disabled={busy}>
            {busy && <Spinner />}
            {run.state === "failed" ? "Try again from here" : "Finish this run"}
          </button>
        </div>
      )}
    </div>
  );
}

const short = (text: string | null) => (text && text.length > 400 ? `${text.slice(0, 400)}…` : text);

function Mark({ state }: { state: StageState }) {
  if (state === "running") return <Spinner className="mt-0.5 size-4.5 shrink-0" />;
  const done = state === "done";
  const failed = state === "failed";
  return (
    <svg viewBox="0 0 18 18" className="mt-0.5 size-4.5 shrink-0" fill="none" role="img" aria-label={done ? "Done" : failed ? "Failed" : "Not started"}>
      <circle cx="9" cy="9" r="8" className={done ? "fill-ink" : failed ? "fill-bad" : "stroke-edge"} strokeWidth="1.5" />
      {done && <path d="m5.8 9.2 2.2 2.2 4.2-4.6" stroke="#000" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />}
      {failed && <path d="m6.3 6.3 5.4 5.4m0-5.4-5.4 5.4" stroke="#000" strokeWidth="1.8" strokeLinecap="round" />}
    </svg>
  );
}

function Clock() {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => clearInterval(timer);
  }, []);
  return <>{seconds}s</>;
}
