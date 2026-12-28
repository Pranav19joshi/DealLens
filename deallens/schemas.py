"""One model per JSON file, plus the config models.

Money is in one currency and one unit per run. Rates and margins are fractions.
"""

from datetime import date
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


UnitScale = Literal["one", "thousand", "lakh", "million", "crore", "billion"]
UNIT_SIZES: dict[str, float] = {"one": 1, "thousand": 1e3, "lakh": 1e5, "million": 1e6, "crore": 1e7, "billion": 1e9}
PeriodType = Literal["TTM", "FY"]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]  # a code such as USD
LEASES_OUT = "Leases aren't counted as debt, because US profit already has the rent taken out"
ODD_PROFIT = "Operating income and EBIT are far apart: one-off items or bad data"
SALES_DROP = "Analysts expect lower sales but higher profit, so last year's sales growth is used instead of their forecast"
ELSEWHERE = "DealLens works best for US and Indian companies. This one is from another country, so treat its value with extra care"
Multiple = Literal["ev_ebitda", "ev_revenue"]
Severity = Literal["low", "medium", "high"]
RiskTier = Literal["Low", "Medium", "High"]
RiskCategory = Literal[
    "legal", "regulation", "customers", "competition", "operations", "management", "accounting", "financing", "other"
]


class Confidence(StrEnum):
    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"

    def lowered(self) -> "Confidence":
        return Confidence.MEDIUM if self is Confidence.HIGH else Confidence.LOW


class Range(Model):
    low: float
    mid: float
    high: float


# --- config/assumptions.yaml -------------------------------------------------


class ValidationSettings(Model):
    ebitda_tolerance_pct_ebitda: float
    ebitda_tolerance_pct_revenue: float


class PeerMix(Model):
    """How many peers of each kind to aim for. Kinds are filled in this order."""

    same_business: int
    similar_size: int
    close_business: int
    size_range: float = Field(gt=1, description="Similar size: yearly sales at most this many times larger or smaller")


class PeerSettings(Model):
    min_ev_ebitda: float
    max_ev_ebitda: float
    min_count: int
    max_count: int
    aim_count: int | None = Field(default=None, description="Fill up to this many with foreign peers and different growth; none means min_count")
    manual_review_below: int
    size_gap_flag: float
    max_growth_gap: float | None = None
    max_ev_revenue: float | None = Field(default=None, description="Lets peers without a usable EV/EBITDA in, up to this EV/Revenue")
    mix: PeerMix | None = None


class CompsSettings(Model):
    min_ebitda_margin: float
    dlom_private: float = Field(ge=0, lt=1)
    dlom_public: float = Field(ge=0, lt=1)
    max_multiple_spread: float | None = None
    growth_effect: float = Field(default=0, ge=0, description="How much higher a multiple is for each point of extra growth")
    max_growth_effect_gap: float = 0.20
    sales_peers_below: float = Field(default=0, ge=0, description="EBITDA margin under which peers without a usable EV/EBITDA count by their sales")
    thin_margin_effect: float = Field(default=0, ge=0, description="How far a sales multiple falls for a much thinner margin than the peer's; 1 is fully")
    max_debt_share: float | None = Field(default=None, description="Net debt over company value; above this there is no fair value")


class WaccSettings(Model):
    statutory_tax: float
    default_beta: float
    private_premium: float
    debt_spread_min: float
    debt_spread_max: float
    debt_spread_default: float
    beta_pull: float = Field(default=0, ge=0, le=1, description="How far each peer beta moves towards 1")


class DcfSettings(Model):
    years: int = Field(default=5, ge=2, le=15)
    growth_min: float
    growth_max: float
    terminal_growth: dict[str, float]
    nwc_pct_of_revenue_change: float
    nwc_pct_max: float
    max_reported_tax: float
    default_tax: float
    grid_wacc_step: float
    grid_growth_step: float
    min_wacc_minus_g: float = Field(gt=0)
    terminal_value_warning: float
    terminal_capex_to_da: float | None = None
    exit_weight: float = Field(default=0, ge=0, le=1, description="Share of the value after the last year that comes from peers' EV/EBITDA")
    exit_cut: float = Field(default=0, ge=0, lt=1, description="Taken off that multiple: by then the company is older and slower")
    mid_year: bool = Field(default=False, description="Cash comes in during a year, not on its last day")


class BlendSettings(Model):
    comps_weight: float = Field(ge=0, le=1)
    learned_weight: float = Field(default=0, ge=0, le=1, description="Share of the learned value; the rest is split as before")
    max_midpoint_gap: float
    medium_midpoint_gap: float | None = None


class DoubtSettings(Model):
    """Signs that a value is likely to be far off. None: High confidence, one: Medium, more: Low."""

    debt_share: float = Field(description="Net debt over company value, above")
    ebitda_margin: float = Field(description="below")
    multiple_spread: float = Field(description="75th over 25th percentile, above")
    growth_above: float
    growth_below: float
    learned_gap: float | None = Field(default=None, description="The learned value is more than this many times larger or smaller")
    typical_error: dict[Literal["High", "Medium", "Low"], float] = Field(
        description="Half of the tested companies missed the market by less than this"
    )


class Limits(Model):
    """Beyond medium is a medium flag, beyond high is a high one."""

    medium: float
    high: float


class RiskSettings(Model):
    net_debt_to_ebitda: Limits = Limits(medium=3.0, high=5.0)
    interest_cover: Limits = Limits(medium=3.0, high=1.5)
    margin_drop: Limits = Limits(medium=0.03, high=0.07)
    fcf_to_net_income: Limits = Limits(medium=0.5, high=0.0)
    max_news: int = 10
    max_news_chars: int = 350
    max_passages: int = 12  # from a PDF
    max_passage_chars: int = 700


class VerdictSettings(Model):
    fair_band: float = Field(default=0.15, gt=0)
    offer_cut: dict[Literal["Low", "Medium", "High"], float] = {"Low": 0.0, "Medium": 0.10, "High": 0.20}


class LearnedModel(Model):
    """config/pricing_model.json: how industry, growth, profit and debt go with EV/EBITDA (as logs)."""

    fitted: date
    companies: int
    average: float
    countries: dict[str, float]
    industries: dict[str, tuple[float, int]] = Field(description="Sum and count, by industry and by country|industry")
    shrink: float
    weights: list[float]
    means: list[float]
    spreads: list[float]
    half_range: float = Field(description="Half of unseen companies were closer than this")
    shares: "LearnedModel | None" = Field(default=None, description="The same for the value of the shares / EBITDA")
    profit: "LearnedModel | None" = Field(default=None, description="The same for the value of the shares / net income")


class Assumptions(Model):
    validation: ValidationSettings
    peers: PeerSettings
    comps: CompsSettings
    wacc: WaccSettings
    dcf: DcfSettings
    blend: BlendSettings
    doubts: DoubtSettings | None = None
    risk: RiskSettings = RiskSettings()
    verdict: VerdictSettings = VerdictSettings()
    # Too long to save with every run; the run keeps its result.
    learned: LearnedModel | None = Field(default=None, exclude=True)


# --- config/market.yaml ------------------------------------------------------


class MarketRates(Model):
    bond_yield: float
    bond_yield_source: str
    bond_yield_date: date
    default_spread: float
    equity_risk_premium: float
    premium_source: str
    premium_date: date

    @property
    def risk_free(self) -> float:
        return self.bond_yield - self.default_spread


# --- request.json ------------------------------------------------------------


class RunRequest(Model):
    """What the user typed, kept so a failed run can be tried again."""

    ticker: str | None = None
    pdf_name: str | None = Field(default=None, description="The uploaded file's name; the file is document.pdf")
    typed: bool = Field(default=False, description="No PDF: the user types the figures")
    asking_price: float | None = Field(default=None, gt=0, description="For all the shares")
    price_currency: Currency | None = Field(
        default=None, description="INR means crore, others mean million; none means the run's own unit"
    )


# --- deal.json ---------------------------------------------------------------


class Deal(Model):
    run_id: str
    mode: Literal["ticker", "pdf"]
    company_name: str
    ticker: str | None = None
    asking_price_equity: float | None = Field(default=None, gt=0)
    currency: str
    unit_scale: UnitScale

    @model_validator(mode="after")
    def _ticker_mode_needs_ticker(self):
        if self.mode == "ticker" and not self.ticker:
            raise ValueError("ticker mode needs a ticker")
        return self


# --- financials.json ---------------------------------------------------------


class Source(Model):
    field: str
    page: int
    text: str


class Financials(Model):
    company_name: str
    business_summary: str
    industry: str = ""
    is_private: bool
    country: str
    currency: str
    unit_scale: UnitScale
    period_type: PeriodType
    period_end: date
    revenue: float | None = None
    revenue_prior: float | None = None
    expected_growth: float | None = Field(
        default=None, description="Analysts' average sales growth forecast for the 12 months after period_end"
    )
    gross_profit: float | None = None
    ebitda: float | None = None
    ebitda_prior: float | None = None
    ebit: float | None = None
    da: float | None = Field(default=None, ge=0)
    interest_expense: float | None = Field(default=None, ge=0)
    tax_rate: float | None = None
    net_income: float | None = None
    capex: float | None = Field(default=None, ge=0, description="Cash spent, positive")
    working_capital_change: float | None = Field(
        default=None, description="Increase in net working capital; positive uses cash"
    )
    fcf: float | None = None
    total_debt: float | None = Field(default=None, ge=0)
    cash: float | None = Field(default=None, ge=0)
    minority_interest: float | None = Field(
        default=None, description="Share of subsidiaries owned by outsiders"
    )
    stakes: float | None = Field(
        default=None, ge=0, description="Shares of other companies whose profit isn't in EBITDA, at book value"
    )
    sources: list[Source] = []
    flags: list[str] = []
    confirmed: bool = False

    @property
    def past_growth(self) -> float | None:
        return self.revenue / self.revenue_prior - 1 if self.revenue and (self.revenue_prior or 0) > 0 else None


# --- extraction.json (PDF only) ----------------------------------------------

Amount = float | None


class PdfFigures(Model):
    """Figures from a PDF, in the unit the PDF uses. These are what the user confirms."""

    revenue: Amount = None
    revenue_prior: Amount = None
    gross_profit: Amount = None
    ebit: Amount = Field(default=None, description="Operating profit without other income")
    ebit_prior: Amount = None
    da: Amount = Field(default=None, ge=0)
    da_prior: Amount = Field(default=None, ge=0)
    printed_ebitda: Amount = Field(default=None, description="Used only when EBIT or D&A is missing")
    printed_ebitda_prior: Amount = None
    interest_expense: Amount = Field(default=None, ge=0)
    profit_before_tax: Amount = None
    tax: Amount = None
    net_income: Amount = None
    operating_cash_flow: Amount = None
    capex: Amount = Field(default=None, ge=0)
    total_debt: Amount = Field(default=None, ge=0)
    lease_debt: Amount = Field(default=None, ge=0, description="The part of total_debt that is leases")
    cash: Amount = Field(default=None, ge=0)
    minority_interest: Amount = None


class PdfDraft(Model):
    company_name: str = Field(max_length=200)
    business_summary: str = Field(max_length=2000)
    country: str = Field(pattern=r"^[A-Z]{2}$")
    is_private: bool
    currency: Currency | None
    unit: UnitScale | None
    period_end: date | None
    figures: PdfFigures


class Extraction(Model):
    """What was read from the PDF, waiting for the user."""

    draft: PdfDraft
    sources: list[Source] = []
    warnings: list[str] = []
    price_mentions: list[str] = Field(default=[], description="Lines that state an asking price. Never sent to the LLM")


class PdfPages(Model):
    """The text of every page, without asking prices."""

    pages: list[str]


class ReadFigure(Model):
    field: Literal[
        "revenue", "other_income", "gross_profit", "operating_income", "ebitda", "finance_costs", "depreciation",
        "profit_before_exceptional", "profit_before_tax", "tax", "net_income", "cash_equivalents", "bank_balances",
        "short_term_investments", "borrowings", "lease_liabilities", "minority_interest", "operating_cash_flow", "capex",
    ]  # fmt: skip
    label: str = Field(description="The row's own words")
    page: int
    current: str | None = Field(description="Exactly as printed, for the newest full year")
    prior: str | None = Field(description="Exactly as printed, for the full year before")


class ReadAnswer(Model):
    """What the LLM returns for the extract job."""

    company_name: str | None
    business_summary: str | None
    country: str | None
    is_listed: bool | None
    currency: str | None = Field(description="Three-letter code, such as GBP")
    unit: UnitScale | None
    period_end: str | None = Field(description="YYYY-MM-DD")
    figures: list[ReadFigure]


# --- peers.json --------------------------------------------------------------


Business = Literal["same", "close"]


class Peer(Model):
    ticker: str
    name: str
    ev_ebitda: float | None = None
    ev_revenue: float | None = None
    growth: float | None = None
    expected_growth: float | None = None
    ebitda_margin: float | None = None
    beta: float | None = None
    debt_to_equity: float | None = Field(
        default=None, ge=0, description="Total debt / market cap"
    )
    listing_country: str
    period_type: PeriodType
    why_similar: str = ""
    industry: str = ""
    business: Business = "same"
    similar_size: bool = False
    by_sales: bool = Field(default=False, description="Has no usable EV/EBITDA, so its EV/Revenue counts")
    fx_rate: float = Field(default=1.0, gt=0)
    flags: list[str] = []


class PeerCandidate(Model):
    """A proposed peer after fetching, before filtering. Not saved."""

    peer: Peer
    company_id: str = Field(description="Same value for every listing of one company")
    home_country: str
    is_bank_or_insurer: bool = False
    revenue_vs_target: float | None = Field(
        default=None, gt=0, description="Peer revenue / target revenue, same currency"
    )
    fetch_error: str | None = None
    description: str = ""
    unrelated: str | None = Field(default=None, description="Why the check found its business too different")


class PeerIdea(Model):
    ticker: str = Field(description="Yahoo Finance ticker, e.g. TCS.NS or MSFT")
    name: str = Field(description="The company's current full name")
    why_similar: str = Field(description="One short sentence")
    business: Business = Field(
        default="same", description="same: sells the same things to the same customers. close: a neighbouring business"
    )


class PeerIdeas(Model):
    """What the LLM returns for the peers job."""

    peers: list[PeerIdea]


class PeerJudgement(Model):
    id: str
    business: Literal["same", "close", "unrelated"]
    why: str = Field(description="One short sentence")


class PeerJudgements(Model):
    """What the LLM returns after reading the companies' real descriptions."""

    companies: list[PeerJudgement]


class ExcludedPeer(Model):
    ticker: str
    reason: str


class PeerSet(Model):
    primary_multiple: Multiple
    confidence: Confidence
    selected: list[Peer]
    excluded: list[ExcludedPeer] = []
    warnings: list[str] = []


# --- risks.json --------------------------------------------------------------


class QuantFlag(Model):
    metric: str
    value: float | None
    threshold: float
    severity: Severity


class QualFlag(Model):
    category: str
    severity: Severity
    summary: str
    quote: str
    source: str
    verified: bool = False


class Risks(Model):
    risk_tier: RiskTier
    quant_flags: list[QuantFlag] = []
    qual_flags: list[QualFlag] = []
    protections: list[str] = []
    news_count: int = Field(default=0, description="Stories read; 0 means only ratios were checked")
    passage_count: int = Field(default=0, description="Passages of the PDF or the filing read")
    filing: str | None = Field(default=None, description="The company report read in ticker mode")
    notes: list[str] = Field(default=[], description="What couldn't be checked")


class RiskIdea(Model):
    category: RiskCategory
    severity: Severity
    summary: str = Field(description="One short sentence")
    quote: str = Field(description="Copied exactly from the source, at least 20 characters")
    source_id: str = Field(description="The id of the news item, e.g. N1")
    protection: str = Field(description="One short deal term that would limit this risk, or an empty string")


class RiskIdeas(Model):
    """What the LLM returns for the risk job."""

    flags: list[RiskIdea]


class MemoDraft(Model):
    """What the LLM returns for the memo job. Numbers appear only as {{placeholders}}."""

    summary: str = Field(description="2 to 3 sentences: what the company does and the conclusion")
    valuation: str = Field(description="One short paragraph")
    risks: str = Field(description="One short paragraph")
    next_steps: list[str] = Field(description="2 to 4 short actions for the buyer")


# --- valuation.json ----------------------------------------------------------


class AssumptionsUsed(Model):
    settings: Assumptions
    market: MarketRates


class CompsResult(Model):
    multiple_used: Multiple
    metric: float
    multiple: Range
    enterprise_value: Range
    dlom: float
    equity: Range


class WaccResult(Model):
    risk_free: float
    unlevered_beta: float
    debt_to_equity: float
    relevered_beta: float
    cost_of_equity: float
    cost_of_debt: float
    debt_weight: float
    wacc: float


class DcfYear(Model):
    year: int
    growth: float
    revenue: float
    ebit: float
    da: float
    capex: float
    nwc_change: float
    fcff: float


class DcfResult(Model):
    wacc: WaccResult
    tax_rate: float
    nwc_pct: float
    terminal_growth: float
    growth_basis: Literal["past", "expected"] = "past"
    years: list[DcfYear]
    enterprise_value: float
    exit_multiple: float | None = Field(default=None, description="EV/EBITDA used for part of the value after the last year")
    terminal_value_share: float
    grid_wacc: list[float]
    grid_growth: list[float]
    grid_equity: list[list[float | None]] = Field(
        description="Rows follow grid_wacc, columns follow grid_growth"
    )
    equity: Range


class Overrides(Model):
    """The user's own choices from the dashboard. None keeps the calculated value."""

    growth: float | None = Field(default=None, ge=-0.10, le=0.25, description="Revenue growth in year 1")
    discount_rate: float | None = Field(default=None, ge=0.03, le=0.30)
    terminal_growth: float | None = Field(default=None, ge=0, le=0.08)
    ebit_margin: float | None = Field(default=None, gt=0, le=0.90)
    excluded_peers: list[str] = Field(default=[], max_length=20)

    @property
    def any(self) -> bool:
        return self != Overrides()


class Valuation(Model):
    assumptions: AssumptionsUsed
    overrides: Overrides = Overrides()
    net_debt: float
    minority_interest: float = 0
    stakes: float = 0
    peer_count: int
    comps: CompsResult | None
    dcf: DcfResult | None
    ml_model: Range | None = None
    blended: Range | None
    confidence: Confidence
    typical_error: float | None = Field(default=None, description="0.3 means half of the tested companies with this confidence missed the market by less than 30%")
    warnings: list[str] = []


# --- verdict.json ------------------------------------------------------------


class Verdict(Model):
    verdict: Literal[
        "Strong Buy",
        "Buy with Protections",
        "Potential Value Trap",
        "Fair Deal / Negotiate",
        "Negotiate Down",
        "Overpriced",
        "Hard Pass",
        "Valuation Only",
        "Manual Review",
    ]
    price_gap_pct: float | None = None
    margin_of_safety_pct: float | None = None
    offer_low: float | None = None
    offer_high: float | None = None
    reasons: list[str] = []


# --- market_check.json (ticker mode only, never sent to the LLM) ---------------


class MarketCheck(Model):
    market_cap: float
    fair_mid: float | None
    fair_vs_market_pct: float | None


# --- status.json -------------------------------------------------------------


class StageStatus(Model):
    state: Literal["pending", "running", "needs_confirmation", "done", "failed"] = "pending"
    error: str | None = None
    seconds: float | None = None
    tokens: int | None = None


class Status(Model):
    run_id: str
    stages: dict[str, StageStatus]
    provider: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    memo_stale: bool = False
