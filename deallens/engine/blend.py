"""Combine comps and DCF into one equity range."""

from deallens.schemas import BlendSettings, Range


def midpoint_gap(comps: Range, dcf: Range) -> float:
    """Gap between the midpoints, as a share of their average."""
    average = (comps.mid + dcf.mid) / 2
    return abs(comps.mid - dcf.mid) / average if average > 0 else float("inf")


def mix(first: Range, second: Range, share: float) -> Range:
    """share is how much of the first one to use."""
    return Range(**{k: share * getattr(first, k) + (1 - share) * getattr(second, k) for k in ("low", "mid", "high")})


def blend(comps: Range, dcf: Range | None, settings: BlendSettings) -> tuple[Range, bool]:
    """Returns the blended range, and whether the two midpoints disagree too much."""
    if dcf is None:
        return comps, False

    w = settings.comps_weight
    blended = Range(
        low=w * comps.low + (1 - w) * dcf.low,
        mid=w * comps.mid + (1 - w) * dcf.mid,
        high=w * comps.high + (1 - w) * dcf.high,
    )
    return blended, midpoint_gap(comps, dcf) > settings.max_midpoint_gap
