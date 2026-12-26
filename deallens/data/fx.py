"""Exchange rates from Yahoo."""

from functools import lru_cache

import yfinance as yf

from deallens.data.errors import MarketDataError


@lru_cache(maxsize=None)
def get_rate(source: str, target: str) -> float:
    """How many units of target one unit of source buys."""
    if source == target:
        return 1.0
    try:
        closes = yf.Ticker(f"{source}{target}=X").history(period="5d")["Close"].dropna()
    except Exception as e:
        raise MarketDataError(f"no {source}/{target} exchange rate ({e})") from e
    if closes.empty:
        raise MarketDataError(f"no {source}/{target} exchange rate")
    return float(closes.iloc[-1])
