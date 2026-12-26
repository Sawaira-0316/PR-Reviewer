def total_cents(prices_cents: list[int]) -> int:
    return sum(prices_cents)


def is_paid_in_full(prices: list[float], paid: float) -> bool:
    return sum(prices) == paid
