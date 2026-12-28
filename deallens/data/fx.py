"""Exchange rates from Yahoo."""

from functools import lru_cache

import yfinance as yf

from deallens.data.errors import MarketDataError


@lru_cache(maxsize=None)
def get_rate(source: str, target: str) -> float:
    """How many units of target one unit of source buys."""
    if source == target:
        return 1.0
    if (rate := _latest(source, target)) is not None:
        return rate
    # Yahoo lacks some pairs, such as SAR to INR, but has nearly every currency against the dollar.
    if "USD" not in (source, target):
        first, second = _latest(source, "USD"), _latest("USD", target)
        if first is not None and second is not None:
            return first * second
    raise MarketDataError(f"no {source}/{target} exchange rate")


def _latest(source: str, target: str) -> float | None:
    try:
        closes = yf.Ticker(f"{source}{target}=X").history(period="5d")["Close"].dropna()
    except Exception as e:
        raise MarketDataError(f"no {source}/{target} exchange rate ({e})") from e
    return None if closes.empty else float(closes.iloc[-1])
