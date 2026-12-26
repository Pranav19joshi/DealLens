from datetime import date
from pathlib import Path

import pytest

from deallens.config import load_assumptions, load_market
from deallens.schemas import Financials, Peer, PeerCandidate

# A frozen copy, so tuning config/ doesn't break the tests.
TEST_CONFIG = Path(__file__).parent / "config"


@pytest.fixture
def assumptions():
    return load_assumptions(TEST_CONFIG)


@pytest.fixture
def inr():
    return load_market("INR", TEST_CONFIG)


@pytest.fixture
def usd():
    return load_market("USD", TEST_CONFIG)


@pytest.fixture
def make_fin():
    def make(**changes) -> Financials:
        base = dict(
            company_name="Test Co", business_summary="Makes things", is_private=True,
            country="IN", currency="INR", unit_scale="crore",
            period_type="FY", period_end=date(2026, 3, 31),
            revenue=500, revenue_prior=425, gross_profit=210, ebitda=90, ebit=72, da=18,
            interest_expense=8, tax_rate=0.26, net_income=47, capex=22, total_debt=80, cash=30,
        )
        return Financials(**{**base, **changes})

    return make


@pytest.fixture
def make_candidate():
    def make(ticker, country="IN", **changes) -> PeerCandidate:
        outer = {
            k: changes.pop(k)
            for k in ("company_id", "home_country", "is_bank_or_insurer", "revenue_vs_target", "fetch_error")
            if k in changes
        }
        peer = dict(
            ticker=ticker, name=ticker, listing_country=country, period_type="TTM",
            ev_ebitda=12, ev_revenue=2, growth=0.15, ebitda_margin=0.18, beta=1.1, debt_to_equity=0.3,
        )
        return PeerCandidate(
            peer=Peer(**{**peer, **changes}), **{"company_id": ticker, "home_country": country, **outer}
        )

    return make
