"use client";

import { Fragment, useState } from "react";
import { ErrorNote, Section, Spinner } from "@/components/ui";
import type { Run } from "@/lib/api";

export default function Memo({ run, dirty, send }: { run: Run; dirty: boolean; send: (action: string) => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const stage = run.status.stages.memo;
  const writing = run.state === "running";
  const stale = run.status.memo_stale;

  async function act(action: string) {
    setBusy(true);
    setError("");
    try {
      await send(action);
    } catch (e) {
      setError((e as Error).message);
    }
    setBusy(false);
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(run.memo!);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setError("The browser didn't allow copying.");
    }
  }

  return (
    <Section
      title="Deal memo"
      note="Written by AI. Every number in it was filled in by code."
      action={run.memo && !writing && <button className="btn h-8" onClick={copy}>{copied ? "Copied" : "Copy"}</button>}
    >
      <div className="space-y-5">
        {writing && (
          <p className="flex items-center gap-3 text-sm text-soft"><Spinner /> Writing the memo</p>
        )}
        {!writing && stage.state === "failed" && (
          <div className="space-y-3">
            <ErrorNote>The memo couldn&apos;t be written. {stage.error?.slice(0, 300)}</ErrorNote>
            <button className="btn" onClick={() => act("retry")} disabled={busy}>{busy && <Spinner />}Try again</button>
          </div>
        )}
        {!writing && stage.state !== "failed" && (stale || !run.memo) && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-warn/30 bg-warn/10 px-4 py-3 text-sm">
            <span className="text-warn">{run.memo ? "Outdated: the numbers changed after this memo was written." : "This run has no memo yet."}</span>
            <button className="btn h-8" onClick={() => act("memo")} disabled={busy || dirty} title={dirty ? "Save your changes first" : undefined}>
              {busy && <Spinner />}{run.memo ? "Rewrite memo" : "Write memo"}
            </button>
          </div>
        )}
        {error && <ErrorNote>{error}</ErrorNote>}
        {run.memo && !writing && (
          <article className={`mx-auto max-w-2xl transition-opacity ${stale || dirty ? "opacity-55" : ""}`}>
            <Markdown text={run.memo} />
          </article>
        )}
      </div>
    </Section>
  );
}

// --- The memo uses a small, known part of Markdown, so no library is needed. HTML is never rendered. ---

function inline(text: string): React.ReactNode {
  const clean = (s: string) => s.replace(/\\([\\`*_[\]<>|#])/g, "$1");
  return text.split(/(\*\*(?:\\.|[^*])+\*\*)/).map((part, i) =>
    part.startsWith("**") && part.length > 4 ? <strong key={i} className="font-semibold text-ink">{clean(part.slice(2, -2))}</strong> : <Fragment key={i}>{clean(part)}</Fragment>,
  );
}

const cells = (line: string) => line.split(/(?<!\\)\|/).slice(1, -1).map((c) => c.trim());

function Markdown({ text }: { text: string }) {
  const lines = text.split("\n");
  const out: React.ReactNode[] = [];
  for (let i = 0; i < lines.length; ) {
    const line = lines[i];
    const block = (match: RegExp) => {
      const from = i;
      while (i < lines.length && match.test(lines[i])) i++;
      return lines.slice(from, i);
    };
    if (line.startsWith("# ")) {
      i++; // the page already has the title
    } else if (line.startsWith("## ")) {
      out.push(<h3 key={i} className="mt-8 mb-2.5 text-base font-semibold tracking-tight text-ink">{inline(line.slice(3))}</h3>);
      i++;
    } else if (/^---+$/.test(line)) {
      out.push(<hr key={i} className="my-6 border-line" />);
      i++;
    } else if (line.startsWith("|")) {
      const key = i;
      const [head, , ...rows] = block(/^\|/).map(cells);
      out.push(
        <div key={key} className="my-4 overflow-x-auto">
          <table className="w-full text-left text-[13px] tabular-nums">
            <thead className="text-dim"><tr>{head.map((c, n) => <th key={n} className="py-2 pr-4 font-normal">{inline(c)}</th>)}</tr></thead>
            <tbody className="divide-y divide-line border-y border-line">
              {rows.map((r, n) => <tr key={n}>{r.map((c, m) => <td key={m} className="py-2 pr-4">{inline(c)}</td>)}</tr>)}
            </tbody>
          </table>
        </div>,
      );
    } else if (/^\s*- /.test(line)) {
      const key = i;
      out.push(
        <ul key={key} className="my-3 space-y-1.5">
          {block(/^\s*- /).map((item, n) => (
            <li key={n} className={`relative break-words ${/^\s/.test(item) ? "ml-9 text-[13px] text-dim" : "ml-4"}`}>
              <span className="absolute -left-4 text-dim">–</span>
              {inline(item.replace(/^\s*- /, ""))}
            </li>
          ))}
        </ul>,
      );
    } else if (line.trim()) {
      out.push(<p key={i} className="my-3">{inline(line)}</p>);
      i++;
    } else {
      i++;
    }
  }
  return <div className="text-sm leading-relaxed text-[#c4c4c4]">{out}</div>;
}
