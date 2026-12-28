"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import Confirm from "@/components/Confirm";
import Progress from "@/components/Progress";
import Results from "@/components/Results";
import { ErrorNote, Spinner } from "@/components/ui";
import { call, ELSEWHERE, eventsUrl, type Run } from "@/lib/api";

export default function Page() {
  return (
    <Suspense fallback={<Loading />}>
      <Loader />
    </Suspense>
  );
}

const Loading = () => (
  <div className="flex justify-center py-40 text-soft">
    <Spinner className="size-5" />
  </div>
);

function Loader() {
  const id = useSearchParams().get("id") ?? "";
  return <RunPage key={id} id={id} />;
}

function RunPage({ id }: { id: string }) {
  const [run, setRun] = useState<Run | null>(null);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState(false);
  const path = `/runs/${encodeURIComponent(id)}`;

  const refresh = useCallback(async () => {
    try {
      setRun(await call<Run>(path));
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, [path]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  // The run lives on the server, so this only follows it. A refresh picks it up again.
  const running = run?.state === "running";
  useEffect(() => {
    if (!running) return;
    const source = new EventSource(eventsUrl(id));
    let timer: ReturnType<typeof setTimeout>;
    source.onmessage = () => {
      clearTimeout(timer);
      timer = setTimeout(refresh, 80);
    };
    source.addEventListener("end", () => {
      source.close();
      clearTimeout(timer);
      refresh();
    });
    return () => {
      clearTimeout(timer);
      source.close();
    };
  }, [running, id, refresh]);

  /** Starts background work, such as a retry, then follows it. */
  async function send(action: string, body: unknown = {}) {
    await call(`${path}/${action}`, body);
    await refresh();
  }

  if (!run) {
    return error ? (
      <div className="mx-auto max-w-lg space-y-4 px-5 py-32 text-center">
        <ErrorNote>{error}</ErrorNote>
        <Link href="/" className="btn">Back to home</Link>
      </div>
    ) : (
      <Loading />
    );
  }
  // Everything but the memo is ready before the memo is written.
  const ready = run.valuation && run.verdict && run.base && run.deal && run.peers && run.risks && run.status.stages.verdict?.state === "done";
  const care = run.financials?.flags.find((f) => f.startsWith(ELSEWHERE));
  return (
    <div className="mx-auto max-w-6xl px-5 py-8 sm:py-12">
      {error && <div className="mb-6"><ErrorNote>{error}</ErrorNote></div>}
      {care && <p role="note" className="mb-6 rounded-lg border border-warn/30 bg-warn/10 px-4 py-3 text-sm text-warn">{care}.</p>}
      {run.extraction && (run.state === "needs_confirmation" || (editing && run.state !== "running")) ? (
        <Confirm
          run={run}
          confirm={async (body) => {
            await send("confirm", body);
            setEditing(false);
          }}
          cancel={run.state === "needs_confirmation" ? undefined : () => setEditing(false)}
        />
      ) : ready ? (
        <Results run={run} send={send} edit={run.extraction && run.state !== "running" ? () => setEditing(true) : undefined} />
      ) : (
        <Progress run={run} send={send} />
      )}
    </div>
  );
}
