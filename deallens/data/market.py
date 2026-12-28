"""Company data from Yahoo, through yfinance.

Amounts are whole units of the company's reporting currency, except market_cap,
which is in the currency its shares trade in.
"""

import re
import threading
import unicodedata
from dataclasses import dataclass, field
from datetime import date

import pandas as pd
import yfinance as yf

from deallens.data.errors import MarketDataError
from deallens.data.fx import get_rate
from deallens.schemas import ODD_PROFIT, SALES_DROP, PeriodType

# Yahoo exchange code -> country of listing
EXCHANGES = {
    "NSI": "IN", "BSE": "IN",
    "NMS": "US", "NGM": "US", "NCM": "US", "NYQ": "US", "ASE": "US", "PCX": "US", "BTS": "US",
    "PNK": "US", "OQB": "US", "OQX": "US", "OEM": "US",
    "LSE": "GB", "GER": "DE", "FRA": "DE", "PAR": "FR", "AMS": "NL", "MIL": "IT", "MCE": "ES",
    "EBS": "CH", "STO": "SE", "CPH": "DK", "HEL": "FI", "OSL": "NO", "BRU": "BE",
    "JPX": "JP", "HKG": "HK", "SHH": "CN", "SHZ": "CN", "KSC": "KR", "KOE": "KR", "TAI": "TW",
    "SES": "SG", "ASX": "AU", "TOR": "CA", "SAO": "BR", "MEX": "MX", "SAU": "SA", "JNB": "ZA",
    "VIE": "AT", "LIS": "PT", "ISE": "IE", "WSE": "PL", "PRA": "CZ", "ATH": "GR", "IST": "TR", "TLV": "IL",
    "DFM": "AE", "DOH": "QA", "KUW": "KW", "CAI": "EG", "JKT": "ID", "KLS": "MY", "SET": "TH", "PHS": "PH",
    "TWO": "TW", "NZE": "NZ", "VAN": "CA", "NEO": "CA", "CNQ": "CA", "BUE": "AR", "SGO": "CL", "IOB": "GB",
}  # fmt: skip

# Yahoo country name -> the same codes, used to spot a company's home listing
COUNTRIES = {
    "India": "IN", "United States": "US", "United Kingdom": "GB", "Germany": "DE", "France": "FR",
    "Netherlands": "NL", "Italy": "IT", "Spain": "ES", "Switzerland": "CH", "Sweden": "SE",
    "Denmark": "DK", "Finland": "FI", "Norway": "NO", "Belgium": "BE", "Japan": "JP",
    "Hong Kong": "HK", "China": "CN", "South Korea": "KR", "Taiwan": "TW", "Singapore": "SG",
    "Australia": "AU", "Canada": "CA", "Brazil": "BR", "Mexico": "MX", "Saudi Arabia": "SA",
    "South Africa": "ZA",
}  # fmt: skip

# Beta is measured against the main index where the shares trade.
INDEXES = {
    "IN": "^NSEI", "US": "^GSPC", "GB": "^FTSE", "DE": "^GDAXI", "FR": "^FCHI", "NL": "^AEX",
    "CH": "^SSMI", "JP": "^N225", "HK": "^HSI", "KR": "^KS11", "TW": "^TWII", "AU": "^AXJO",
    "CA": "^GSPTSE", "BR": "^BVSP",
}  # fmt: skip

# Prices quoted in hundredths; Yahoo's market cap is already in the main unit.
SUBUNITS = {"GBp": "GBP", "ILA": "ILS", "ZAc": "ZAR"}

MIN_BETA_MONTHS = 24
MAX_EBIT_GAP = 0.4
MAX_PROFIT_EXCESS = 1.25
MIN_ANALYSTS = 3
MAX_BASE_GAP = 0.10


@dataclass
class PeriodFigures:
    period_type: PeriodType
    period_end: date
    revenue: float
    operating_income: float
    da: float
    # The newest year with sales, which forecasts start from, even if its profit isn't out yet.
    year_end: date | None = None
    year_revenue: float | None = None
    revenue_prior: float | None = None
    ebitda_prior: float | None = None
    gross_profit: float | None = None
    interest_expense: float | None = None
    tax_rate: float | None = None
    net_income: float | None = None
    capex: float | None = None
    working_capital_change: float | None = None
    fcf: float | None = None
    flags: list[str] = field(default_factory=list)

    @property
    def ebitda(self) -> float:
        return self.operating_income + self.da


@dataclass
class CompanyData:
    ticker: str
    name: str
    summary: str
    industry: str
    listing_country: str
    home_country: str
    currency: str
    price_currency: str
    market_cap: float
    beta: float | None
    total_debt: float | None
    cash: float | None
    minority_interest: float | None
    figures: PeriodFigures
    expected_growth: float | None = None
    lease_debt: float | None = None  # part of total_debt
    stakes: float | None = None  # shares of other companies whose profit isn't in EBITDA, at book value
    profit_growth: float | None = None  # forecast, like expected_growth
    based_in: str = ""  # Yahoo's name of the country, also for countries not in COUNTRIES

    def __post_init__(self) -> None:
        # Under US rules rent is taken out of profit, so counting the leases as debt too would subtract them twice.
        self.leases_left_out = 0.0
        if self.home_country == "US" and self.lease_debt and self.total_debt is not None:
            self.leases_left_out = min(self.lease_debt, self.total_debt)
            self.total_debt, self.lease_debt = self.total_debt - self.leases_left_out, None
        self._check_forecast()

    def _check_forecast(self) -> None:
        """Sales that fall while profit rises usually mean a part is being sold, not that the business shrinks."""
        f, forecast = self.figures, self.expected_growth
        if forecast is None or not f.revenue_prior or not forecast < 0 < (self.profit_growth or 0):
            return
        if (past := f.revenue / f.revenue_prior - 1) > forecast:
            self.expected_growth = past
            f.flags.append(SALES_DROP)

    @property
    def well_tested(self) -> bool:
        """The settings and accuracy tests cover only Indian and US companies."""
        return self.listing_country in ("IN", "US") and self.based_in in ("", "India", "United States")

    @property
    def company_id(self) -> str:
        return company_id(self.name)


def company_id(name: str) -> str:
    return "".join(ch for ch in name.casefold() if ch.isalnum())


_LEGAL_WORDS = {
    "the", "ltd", "limited", "inc", "incorporated", "corp", "corporation", "company", "co", "plc", "nv", "sa", "ag", "se",
}  # fmt: skip


def same_company(a: str, b: str) -> bool:
    """Loose match, so 'Wipro' fits 'Wipro Limited' and 'IBM' fits its long name."""

    def words(name: str) -> list[str]:
        name = unicodedata.normalize("NFKD", name).casefold()
        name = "".join(ch for ch in name if not unicodedata.combining(ch))
        return [w for w in re.findall(r"[a-z0-9]+", name.replace(".", "")) if w not in _LEGAL_WORDS]

    first, second = words(a), words(b)
    if not first or not second:
        return False
    if len(first) > 1 and len(second) > 1 and first[:2] == second[:2]:
        return True
    short, long = sorted(("".join(first), "".join(second)), key=len)
    initials = {"".join(w[0] for w in ws) for ws in (first, second) if len(ws) > 1}
    return long.startswith(short) or short in initials


class UnsupportedCompany(MarketDataError):
    """A bank or insurer: EBITDA-based valuation doesn't fit it."""


# --- reading statements --------------------------------------------------------


def _value(df: pd.DataFrame, column, *names: str) -> float | None:
    """The first of these rows that has a number in this column."""
    if column not in df.columns:
        return None
    for name in names:
        if name in df.index and pd.notna(df.at[name, column]):
            return float(df.at[name, column])
    return None


def _columns(df: pd.DataFrame) -> list:
    return sorted(df.columns, reverse=True)


REVENUE = ("Total Revenue", "Operating Revenue")
OPERATING_INCOME = ("Operating Income", "Total Operating Income As Reported")


def _raw(income: pd.DataFrame, cash: pd.DataFrame, column) -> dict[str, float | None]:
    da = _value(income, column, "Reconciled Depreciation")
    if da is None:
        da = _value(cash, column, "Depreciation And Amortization")
    return {
        "revenue": _value(income, column, *REVENUE),
        "operating_income": _value(income, column, *OPERATING_INCOME),
        "da": da,
        "ebit": _value(income, column, "EBIT"),
        "normalized_ebitda": _value(income, column, "Normalized EBITDA"),
        "gross_profit": _value(income, column, "Gross Profit"),
        "interest_expense": _value(income, column, "Interest Expense"),
        "tax": _value(income, column, "Tax Provision"),
        "pretax": _value(income, column, "Pretax Income"),
        "net_income": _value(income, column, "Net Income"),
        "capex": _value(cash, column, "Capital Expenditure"),
        "working_capital": _value(cash, column, "Change In Working Capital"),
        "fcf": _value(cash, column, "Free Cash Flow"),
    }


CORE = ("revenue", "operating_income", "da")  # nothing can be valued without these
CASH_FLOWS = ("capex", "working_capital", "fcf")


def _complete(raw: dict) -> bool:
    return all(raw[k] is not None for k in CORE)


def _trailing_year(income: pd.DataFrame, cash: pd.DataFrame, year_end) -> tuple[dict, date] | None:
    """The sum of the last four quarters, only if all four are complete and in a row.
    Yahoo can publish a new quarter half filled in; then the four before it are used."""
    newest = _columns(income)
    for columns in (newest[:4], newest[1:5]):
        if len(columns) < 4 or columns[0] <= year_end:
            return None
        quarters = [_raw(income, cash, c) for c in columns]
        if 250 <= (columns[0] - columns[3]).days <= 290 and all(_complete(q) for q in quarters):
            break
    else:
        return None
    total = {
        k: None if any(q[k] is None for q in quarters) else sum(q[k] for q in quarters)
        for k in quarters[0]
    }
    return total, columns[0].date()


def _latest_year(years: list[tuple]) -> tuple[int, list[str]]:
    """Yahoo can publish a new year half filled in; then the one before is used."""
    if not years:
        raise MarketDataError("no revenue in the income statement")
    for i, (_, raw) in enumerate(years[:2]):
        if _complete(raw):
            return i, ["The newest year is incomplete, so the year before is used"] if i else []
    missing = next(k for k in CORE if years[0][1][k] is None)
    raise MarketDataError(f"no {missing.replace('_', ' ')} in the statements, so no EBITDA")


def _real_profit(raw: dict, newest_margin: float | None) -> float | None:
    """Yahoo leaves costs out of operating income for some companies, such as HCL.
    It is replaced only when two other Yahoo figures both say it is far too high."""
    if raw["normalized_ebitda"] is None or newest_margin is None:
        return None
    income, normal = raw["operating_income"], raw["normalized_ebitda"] - raw["da"]
    limit = max(normal, newest_margin * raw["revenue"]) * MAX_PROFIT_EXCESS
    return normal if normal > 0 and income > limit else None


def expected_growth(
    estimates: pd.DataFrame | None, period_end: date, year_end: date, year_revenue: float
) -> float | None:
    """Analysts' average sales growth forecast for the 12 months after period_end.
    Mixes the current and next financial years, because period_end can fall inside one.
    year_revenue is the last full year's reported sales, in the currency of the estimates."""
    if estimates is None or not {"0y", "+1y"} <= set(estimates.index):
        return None
    this, following = estimates.loc["0y"], estimates.loc["+1y"]
    if not min(this["numberOfAnalysts"], following["numberOfAnalysts"]) >= MIN_ANALYSTS:
        return None
    last, now, then = this["yearAgoRevenue"], this["avg"], following["avg"]
    if not all(pd.notna(v) and v > 0 for v in (last, now, then)):
        return None
    # Yahoo's starting point is sometimes wrong, as for every Japanese company checked: part of a year,
    # or another way of counting sales. The growth is then wrong too.
    if abs(last / year_revenue - 1) > MAX_BASE_GAP:
        return None
    done = min(max((period_end - year_end).days / 365, 0), 1)
    return float(((1 - done) * now + done * then) / ((1 - done) * last + done * now) - 1)


def profit_growth(estimates: pd.DataFrame | None, period_end: date, year_end: date) -> float | None:
    """Analysts' average growth forecast of profit per share for the 12 months after period_end."""
    if estimates is None or not {"0y", "+1y"} <= set(estimates.index):
        return None
    this, following = estimates.loc["0y"], estimates.loc["+1y"]
    if not min(this["numberOfAnalysts"], following["numberOfAnalysts"]) >= MIN_ANALYSTS:
        return None
    last, now, then = this["yearAgoEps"], this["avg"], following["avg"]
    if not all(pd.notna(v) and v > 0 for v in (last, now, then)):
        return None
    done = min(max((period_end - year_end).days / 365, 0), 1)
    return float(((1 - done) * now + done * then) / ((1 - done) * last + done * now) - 1)


def build_figures(
    annual_income: pd.DataFrame,
    quarterly_income: pd.DataFrame,
    annual_cash: pd.DataFrame,
    quarterly_cash: pd.DataFrame,
    newest_margin: float | None = None,
) -> PeriodFigures:
    """newest_margin is Yahoo's own operating margin, used to check the statements."""
    years = [
        (c, raw)
        for c in _columns(annual_income)
        if (raw := _raw(annual_income, annual_cash, c))["revenue"] is not None
    ]
    newest, flags = _latest_year(years)
    year_end, latest = years[newest]
    prior = None
    if len(years) > newest + 1 and 330 <= (year_end - years[newest + 1][0]).days <= 400:
        prior = years[newest + 1][1]

    revenue_prior = ebitda_prior = None
    if prior and prior["revenue"] > 0:
        revenue_prior = prior["revenue"]
        if _complete(prior):
            ebitda_prior = prior["operating_income"] + prior["da"]

    period_type, period_end = "FY", year_end.date()
    trailing = _trailing_year(quarterly_income, quarterly_cash, year_end)
    if trailing and latest["revenue"] > 0:
        total, period_end = trailing
        period_type = "TTM"
        scale = total["revenue"] / latest["revenue"]
        # Yahoo has too few quarters for a prior trailing year, so keep last full
        # year's growth and margin and scale them to the trailing figures.
        if revenue_prior:
            revenue_prior *= scale
            ebitda_prior = ebitda_prior * scale if ebitda_prior is not None else None
            flags.append("Prior-year figures are scaled from the last full year's growth")
        # Many companies outside the US publish no quarterly cash flow.
        if total["capex"] is None and latest["capex"] is not None:
            for key in CASH_FLOWS:
                total[key] = latest[key] * scale if latest[key] is not None else None
            flags.append("Cash flow figures are scaled from the last full year")
        latest = total

    if (profit := _real_profit(latest, newest_margin)) is not None:
        latest = {**latest, "operating_income": profit}
        flags.append("Yahoo's operating income leaves out costs; its normalized profit is used instead")
        # Last year's figure has the same fault, so it is replaced the same way or left out.
        normal = prior["normalized_ebitda"] if prior else None
        ebitda_prior = normal * (revenue_prior / prior["revenue"]) if normal and revenue_prior else None

    income, ebit = latest["operating_income"], latest["ebit"]
    if ebit is not None and abs(income - ebit) > MAX_EBIT_GAP * max(abs(income), abs(ebit)):
        flags.append(ODD_PROFIT)

    pretax, tax = latest["pretax"], latest["tax"]
    capex, working_capital = latest["capex"], latest["working_capital"]
    interest = latest["interest_expense"]
    return PeriodFigures(
        period_type=period_type,
        period_end=period_end,
        revenue=latest["revenue"],
        operating_income=latest["operating_income"],
        da=latest["da"],
        year_end=years[0][0].date(),
        year_revenue=years[0][1]["revenue"],
        revenue_prior=revenue_prior,
        ebitda_prior=ebitda_prior,
        gross_profit=latest["gross_profit"],
        interest_expense=abs(interest) if interest is not None else None,
        tax_rate=tax / pretax if tax is not None and pretax and pretax > 0 else None,
        net_income=latest["net_income"],
        # Yahoo shows cash going out as negative.
        capex=max(-capex, 0) if capex is not None else None,
        working_capital_change=-working_capital if working_capital is not None else None,
        fcf=latest["fcf"],
        flags=flags,
    )


def statement_currency(
    stated: str, price_currency: str, statement_revenue: float, stated_revenue: float | None, get_rate
) -> str:
    """Yahoo sometimes labels rupee statements as dollars. Its revenue total, which
    is in the stated currency, shows whether the label is right."""

    def close(a: float, b: float) -> bool:
        return 0.4 < a / b < 2.5

    if not stated_revenue or statement_revenue <= 0 or close(statement_revenue, stated_revenue):
        return stated
    if price_currency != stated and close(
        statement_revenue, stated_revenue * get_rate(stated, price_currency)
    ):
        return price_currency
    raise MarketDataError("the currency of the statements is unclear")


def _leases(df: pd.DataFrame, column) -> float | None:
    """Yahoo's "capital" leases include ordinary rent."""
    total = _value(df, column, "Capital Lease Obligations")
    if total is not None:
        return total
    parts = [_value(df, column, f"{term} Capital Lease Obligation") for term in ("Long Term", "Current")]
    return sum(p or 0 for p in parts) if any(p is not None for p in parts) else None


def equity_stakes(quarterly: pd.DataFrame, annual: pd.DataFrame) -> float | None:
    """The newest figure for associates and joint ventures. Many quarterly balance sheets leave it out."""
    sheets = [(c, df) for df in (quarterly, annual) for c in _columns(df)]
    for column, df in sorted(sheets, key=lambda s: s[0], reverse=True):
        if (found := _value(df, column, "Long Term Equity Investment", "Investments In Other Ventures Under Equity Method")) is not None:
            return max(found, 0)
    return None


def latest_balance(quarterly: pd.DataFrame, annual: pd.DataFrame) -> dict[str, float | None]:
    """The newest balance sheet that reports cash."""
    sheets = [(c, df) for df in (quarterly, annual) for c in _columns(df)]
    for column, df in sorted(sheets, key=lambda s: s[0], reverse=True):
        cash = _value(
            df, column, "Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"
        )
        if cash is not None:
            return {
                "total_debt": _value(df, column, "Total Debt"),
                "lease_debt": _leases(df, column),
                "cash": cash,
                "minority_interest": _value(df, column, "Minority Interest"),
            }
    return {"total_debt": None, "lease_debt": None, "cash": None, "minority_interest": None}


def compute_beta(prices: pd.Series, index: pd.Series) -> float | None:
    """Monthly returns against the index. None without two years of history."""

    def returns(series: pd.Series) -> pd.Series:
        clean = series.dropna()
        clean.index = clean.index.tz_localize(None).to_period("M")
        return clean[~clean.index.duplicated(keep="last")].pct_change()

    both = pd.concat([returns(prices), returns(index)], axis=1, join="inner").dropna()
    if len(both) < MIN_BETA_MONTHS or both.iloc[:, 1].var() == 0:
        return None
    return float(both.iloc[:, 0].cov(both.iloc[:, 1]) / both.iloc[:, 1].var())


def is_bank_or_insurer(info: dict) -> bool:
    return (info.get("industry") or "").startswith(("Banks", "Insurance"))


# --- fetching ------------------------------------------------------------------


class YahooSource:
    """Fetches companies and remembers them for the life of the object."""

    def __init__(self) -> None:
        self._companies: dict[str, CompanyData] = {}
        self._indexes: dict[str, pd.Series] = {}
        self._lock = threading.Lock()

    def fetch(self, ticker: str) -> CompanyData:
        if ticker not in self._companies:
            try:
                self._companies[ticker] = self._fetch(ticker)
            except MarketDataError:
                raise
            except Exception as e:  # yfinance raises many kinds of error
                raise MarketDataError(f"Yahoo request failed ({type(e).__name__}: {e})") from e
        return self._companies[ticker]

    def find_ticker(self, name: str, like: str) -> str | None:
        """The company's ticker on the same exchange as the ticker given in like."""
        suffix = like.partition(".")[2]
        try:
            quotes = yf.Search(name, max_results=8, news_count=0).quotes
        except Exception:  # yfinance raises many kinds of error; the peer is then left out
            return None
        for q in quotes:
            symbol = q.get("symbol") or ""
            found = q.get("longname") or q.get("shortname") or ""
            if q.get("quoteType") == "EQUITY" and symbol.partition(".")[2] == suffix and same_company(name, found):
                return symbol
        return None

    def _index(self, symbol: str) -> pd.Series:
        with self._lock:
            if symbol not in self._indexes:
                self._indexes[symbol] = _monthly_closes(yf.Ticker(symbol))
            return self._indexes[symbol]

    def _fetch(self, ticker: str) -> CompanyData:
        company = yf.Ticker(ticker)
        info = company.info or {}
        name = info.get("longName") or info.get("shortName")
        if info.get("quoteType") != "EQUITY" or not name:
            raise MarketDataError("ticker not found, or not a company")
        if is_bank_or_insurer(info):
            raise UnsupportedCompany("bank or insurer")
        listing = EXCHANGES.get(info.get("exchange"))
        if listing is None:
            raise MarketDataError(f"unknown exchange {info.get('exchange')}")
        if not info.get("marketCap") or not info.get("currency") or not info.get("financialCurrency"):
            raise MarketDataError("market cap or currency is missing")

        figures = build_figures(
            company.income_stmt,
            company.quarterly_income_stmt,
            company.cashflow,
            company.quarterly_cashflow,
            info.get("operatingMargins"),
        )
        price_currency = SUBUNITS.get(info["currency"], info["currency"])
        currency = statement_currency(
            info["financialCurrency"], price_currency, figures.revenue, info.get("totalRevenue"), get_rate
        )
        if currency != info["financialCurrency"]:
            figures.flags.append(f"Yahoo labels these statements {info['financialCurrency']}; read as {currency}")
        balance = latest_balance(company.quarterly_balance_sheet, company.balance_sheet)
        beta = None
        if listing in INDEXES:
            beta = compute_beta(_monthly_closes(company), self._index(INDEXES[listing]))

        try:
            estimates = company.revenue_estimate
            base = figures.year_revenue * get_rate(currency, estimates.loc["0y", "currency"])
            forecast = expected_growth(estimates, figures.period_end, figures.year_end, base)
        except Exception:  # forecasts are a bonus; yfinance raises many kinds of error
            forecast = None
        try:
            profit = profit_growth(company.earnings_estimate, figures.period_end, figures.year_end)
        except Exception:
            profit = None

        return CompanyData(
            ticker=ticker,
            name=name,
            summary=info.get("longBusinessSummary") or "",
            industry=info.get("industry") or "",
            listing_country=listing,
            home_country=COUNTRIES.get(info.get("country"), listing),
            based_in=info.get("country") or "",
            currency=currency,
            price_currency=price_currency,
            market_cap=float(info["marketCap"]),
            beta=beta,
            figures=figures,
            expected_growth=forecast,
            profit_growth=profit,
            stakes=equity_stakes(company.quarterly_balance_sheet, company.balance_sheet),
            **balance,
        )


def _monthly_closes(ticker: yf.Ticker) -> pd.Series:
    return ticker.history(period="5y", interval="1mo")["Close"]
