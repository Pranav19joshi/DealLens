export type Range = { low: number; mid: number; high: number };
export type Severity = "low" | "medium" | "high";
export type StageState = "pending" | "running" | "needs_confirmation" | "done" | "failed";
export type RunState = "running" | "complete" | "failed" | "incomplete";
export type Currency = "INR" | "USD";

export type Overrides = {
  growth: number | null;
  discount_rate: number | null;
  terminal_growth: number | null;
  ebit_margin: number | null;
  excluded_peers: string[];
};

export type Valuation = {
  assumptions: { settings: { blend: { comps_weight: number } } };
  peer_count: number;
  comps: { multiple: Range; equity: Range } | null;
  dcf: {
    wacc: { wacc: number };
    terminal_growth: number;
    terminal_value_share: number;
    growth_basis?: "past" | "expected";
    years: { year: number; growth: number; revenue: number; fcff: number }[];
    equity: Range;
  } | null;
  blended: Range | null;
  confidence: "High" | "Medium" | "Low";
  warnings: string[];
  overrides: Overrides;
};

export type Verdict = {
  verdict: string;
  price_gap_pct: number | null;
  offer_low: number | null;
  offer_high: number | null;
  reasons: string[];
};

export type Peer = {
  ticker: string;
  name: string;
  ev_ebitda: number | null;
  ev_revenue: number | null;
  growth: number | null;
  expected_growth?: number | null;
  ebitda_margin: number | null;
  listing_country: string;
  why_similar: string;
  flags: string[];
};

export type Run = {
  run_id: string;
  state: RunState;
  request: { ticker: string; asking_price: number | null; price_currency: Currency | null };
  status: {
    stages: Record<string, { state: StageState; error: string | null; seconds: number | null; tokens: number | null }>;
    provider: string | null;
    model: string | null;
    memo_stale: boolean;
  };
  deal: { company_name: string; ticker: string; asking_price_equity: number | null; currency: Currency; unit_scale: string } | null;
  financials: {
    revenue: number;
    ebitda: number | null;
    revenue_prior: number | null;
    expected_growth?: number | null;
    period_type: string;
    period_end: string;
    flags: string[];
  } | null;
  peers: {
    primary_multiple: "ev_ebitda" | "ev_revenue";
    selected: Peer[];
    excluded: { ticker: string; reason: string }[];
  } | null;
  risks: {
    risk_tier: "Low" | "Medium" | "High";
    quant_flags: { metric: string; value: number | null; threshold: number; severity: Severity }[];
    qual_flags: { category: string; severity: Severity; summary: string; quote: string; source: string; verified: boolean }[];
    protections: string[];
    news_count: number;
    notes: string[];
  } | null;
  valuation: Valuation | null;
  verdict: Verdict | null;
  market_check: { market_cap: number; fair_vs_market_pct: number | null } | null;
  memo: string | null;
  base: {
    blended: Range | null;
    growth: number | null;
    discount_rate: number | null;
    terminal_growth: number | null;
    ebit_margin: number | null;
    risk_free: number;
  } | null;
};

export type RunRow = {
  run_id: string;
  ticker: string;
  company_name: string | null;
  state: RunState;
  verdict: string | null;
  fair_mid: number | null;
  currency: Currency | null;
  unit_scale: string | null;
};

export type Config = { ready: boolean; problem?: string; provider?: string; model?: string };

export async function call<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  let reply: Response;
  try {
    reply = await fetch(`/api${path}`, {
      method: body === undefined ? "GET" : "POST",
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
  } catch (e) {
    if (signal?.aborted) throw e;
    throw new Error("Can't reach DealLens. Is the server still running?");
  }
  const data = await reply.json().catch(() => null);
  if (!reply.ok) {
    const detail = data?.detail;
    throw new Error(typeof detail === "string" ? detail : "Please check what you typed.");
  }
  return data as T;
}

export const eventsUrl = (id: string) => `/api/runs/${encodeURIComponent(id)}/events`;

// --- formatting ---------------------------------------------------------------

const digits = (n: number) => (Math.abs(n) >= 100 ? 0 : Math.abs(n) >= 10 ? 1 : 2);
const number = (n: number, locale: string) => n.toLocaleString(locale, { maximumFractionDigits: digits(n) });

/** Short form of an amount in crore (INR) or million (USD). */
export function money(value: number | null | undefined, currency: Currency | null | undefined): string {
  if (value == null) return "–";
  const sign = value < 0 ? "-" : "";
  const v = Math.abs(value);
  if (currency === "INR") {
    return v >= 1e5 ? `${sign}₹${number(v / 1e5, "en-IN")} lakh cr` : `${sign}₹${number(v, "en-IN")} cr`;
  }
  if (v >= 1e6) return `${sign}$${number(v / 1e6, "en-US")}T`;
  return v >= 1e3 ? `${sign}$${number(v / 1e3, "en-US")}B` : `${sign}$${number(v, "en-US")}M`;
}

export const pct = (v: number | null | undefined, places = 1) => (v == null ? "–" : `${(v * 100).toFixed(places)}%`);
export const times = (v: number | null | undefined) => (v == null ? "–" : `${v.toFixed(1)}x`);

export type Tone = "good" | "warn" | "bad" | "info" | "none";

export function verdictTone(verdict: string | null | undefined): Tone {
  if (verdict === "Strong Buy" || verdict === "Buy with Protections") return "good";
  if (verdict === "Fair Deal / Negotiate") return "info";
  if (verdict === "Negotiate Down" || verdict === "Potential Value Trap") return "warn";
  if (verdict === "Overpriced" || verdict === "Hard Pass") return "bad";
  return "none";
}
