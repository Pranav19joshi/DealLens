"use client";

import { useEffect, useState } from "react";
import { call, type Config, type Tone } from "@/lib/api";

const TONES: Record<Tone, string> = {
  good: "border-good/30 bg-good/10 text-good",
  warn: "border-warn/30 bg-warn/10 text-warn",
  bad: "border-bad/30 bg-bad/10 text-bad",
  info: "border-info/30 bg-info/10 text-info",
  none: "border-edge bg-raised text-soft",
};

export function Badge({ tone = "none", children }: { tone?: Tone; children: React.ReactNode }) {
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-xs font-medium ${TONES[tone]}`}>
      {children}
    </span>
  );
}

export function Spinner({ className = "size-4" }: { className?: string }) {
  return (
    <svg viewBox="0 0 16 16" className={`${className} animate-spin`} fill="none" strokeWidth="2" aria-hidden>
      <circle cx="8" cy="8" r="6" stroke="#333" />
      <path d="M8 2a6 6 0 0 1 6 6" stroke="currentColor" strokeLinecap="round" />
    </svg>
  );
}

export function Section({
  title,
  note,
  action,
  children,
}: {
  title: string;
  note?: React.ReactNode;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className="card animate-rise">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-4 sm:px-6">
        <div>
          <h2 className="text-[15px] font-semibold tracking-tight">{title}</h2>
          {note && <p className="mt-0.5 text-[13px] text-soft">{note}</p>}
        </div>
        {action}
      </div>
      <div className="p-5 sm:p-6">{children}</div>
    </section>
  );
}

export function ErrorNote({ children }: { children: React.ReactNode }) {
  return (
    <p role="alert" className="rounded-lg border border-bad/30 bg-bad/10 px-3.5 py-2.5 text-sm break-words text-bad">
      {children}
    </p>
  );
}

/** Shows which AI is in use, or what is missing. */
export function Provider() {
  const [config, setConfig] = useState<Config | null>(null);
  useEffect(() => {
    call<Config>("/config").then(setConfig, () => setConfig({ ready: false, problem: "The server isn't running" }));
  }, []);
  if (!config) return null;
  return (
    <span className="flex min-w-0 items-center gap-2 font-mono text-xs text-soft" title={config.problem}>
      <span className={`size-1.5 shrink-0 rounded-full ${config.ready ? "bg-good" : "bg-bad"}`} />
      <span className="truncate">{config.ready ? `${config.provider} · ${config.model?.split("/").pop()}` : config.problem}</span>
    </span>
  );
}
