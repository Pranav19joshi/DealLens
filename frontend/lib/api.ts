export type Range = { low: number; mid: number; high: number };
export type Severity = "low" | "medium" | "high";
export type StageState = "pending" | "running" | "needs_confirmation" | "done" | "failed";
export type RunState = "running" | "needs_confirmation" | "complete" | "failed" | "incomplete";
export type Currency = string; // a code such as USD

export type Overrides = {
  growth: number | null;
  discount_rate: number | null;
  terminal_growth: number | null;
  ebit_margin: number | null;
  excluded_peers: string[];
};

export type Valuation = {
  assumptions: { settings: { blend: { comps_weight: number; learned_weight?: number } } };
  peer_count: number;
  comps: { multiple: Range; equity: Range } | null;
  dcf: {
    wacc: { wacc: number };
    terminal_growth: number;
    terminal_value_share: number;
  exit_multiple?: number | null;
    growth_basis?: "past" | "expected";
    years: { year: number; growth: number; revenue: number; fcff: number }[];
    equity: Range;
  } | null;
  blended: Range | null;
  confidence: "High" | "Medium" | "Low";
  typical_error?: number | null;
  ml_model?: Range | null;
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
  by_sales?: boolean;
  growth: number | null;
  expected_growth?: number | null;
  ebitda_margin: number | null;
  listing_country: string;
  why_similar: string;
  business?: "same" | "close";
  similar_size?: boolean;
  flags: string[];
};

export type Unit = "one" | "thousand" | "lakh" | "million" | "crore" | "billion";
export type Figure =
  | "revenue" | "revenue_prior" | "gross_profit" | "ebit" | "ebit_prior" | "da" | "da_prior" | "printed_ebitda" | "printed_ebitda_prior"
  | "interest_expense" | "profit_before_tax" | "tax" | "net_income" | "operating_cash_flow" | "capex" | "total_debt" | "lease_debt" | "cash" | "minority_interest";

export type Draft = {
  company_name: string;
  business_summary: string;
  country: string;
  is_private: boolean;
  currency: Currency | null;
  unit: Unit | null;
  period_end: string | null;
  figures: Record<Figure, number | null>;
};

export type Checked = {
  financials: { revenue: number | null; ebitda: number | null; fcf: number | null; tax_rate: number | null; currency: Currency; flags: string[] } | null;
  errors: string[];
  warnings: string[];
};

export type Run = {
  run_id: string;
  state: RunState;
  request: { ticker: string | null; pdf_name?: string | null; typed?: boolean; asking_price: number | null; price_currency: Currency | null };
  status: {
    stages: Record<string, { state: StageState; error: string | null; seconds: number | null; tokens: number | null }>;
    provider: string | null;
    model: string | null;
    memo_stale: boolean;
  };
  extraction: {
    draft: Draft;
    sources: { field: string; page: number; text: string }[];
    warnings: string[];
    price_mentions: string[];
  } | null;
  deal: { company_name: string; ticker: string | null; asking_price_equity: number | null; currency: Currency; unit_scale: string } | null;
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
    passage_count?: number;
    filing?: string | null;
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
  ticker: string | null;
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
      // The browser sets the type for uploads itself.
      headers: body === undefined || body instanceof FormData ? undefined : { "Content-Type": "application/json" },
      body: body === undefined || body instanceof FormData ? body : JSON.stringify(body),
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

export const documentUrl = (id: string, page?: number) => `/api/runs/${encodeURIComponent(id)}/document${page ? `#page=${page}` : ""}`;

/** How the note about companies outside the US and India starts. The page shows it on top. */
export const ELSEWHERE = "DealLens works best for US and Indian companies";

// --- formatting ---------------------------------------------------------------

const digits = (n: number) => (Math.abs(n) >= 100 ? 0 : Math.abs(n) >= 10 ? 1 : 2);
const number = (n: number, locale: string) => n.toLocaleString(locale, { maximumFractionDigits: digits(n) });

const SIGNS: Record<string, string> = { USD: "$", GBP: "£", EUR: "€" };

/** Short form of an amount in crore (INR) or million (others). */
export function money(value: number | null | undefined, currency: Currency | null | undefined): string {
  if (value == null) return "–";
  const sign = value < 0 ? "-" : "";
  const v = Math.abs(value);
  if (currency === "INR") {
    return v >= 1e5 ? `${sign}₹${number(v / 1e5, "en-IN")} lakh cr` : `${sign}₹${number(v, "en-IN")} cr`;
  }
  const start = sign + (SIGNS[currency ?? "USD"] ?? `${currency} `);
  if (v >= 1e6) return `${start}${number(v / 1e6, "en-US")}T`;
  return v >= 1e3 ? `${start}${number(v / 1e3, "en-US")}B` : `${start}${number(v, "en-US")}M`;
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
