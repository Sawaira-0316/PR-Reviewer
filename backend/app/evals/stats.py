"""Small statistics helpers shared by the eval and the load test."""

import math


def percentile(values: list[float], p: float) -> float | None:
    """The p-th percentile (0 to 100) by the nearest-rank method, or None for no data.

    Nearest rank always returns a number that was really measured, which is what people expect
    from "p95 latency": 95 out of 100 requests were at least this fast.
    """
    if not values:
        return None
    if not 0 <= p <= 100:
        raise ValueError("p must be between 0 and 100")
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


def ratio(numerator: int, denominator: int) -> float | None:
    """numerator / denominator, or None when there is nothing to divide by (not 0 and not 1)."""
    return numerator / denominator if denominator else None
