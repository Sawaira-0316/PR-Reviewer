"""What a review cost, in US dollars.

Prices are written down here, not fetched, so they can go out of date. When Anthropic changes a
price, change it here. A model that is not in the table has no known cost (None), which is
shown as "unknown", never as zero.
"""

from decimal import Decimal

# US dollars per million tokens: (input, output). Source: Anthropic's price list, 2026-12-10.
# Claude Haiku 5.5 costs more for prompts over 100K tokens. One chunk here is far smaller.
PRICES_PER_MILLION: dict[str, tuple[Decimal, Decimal]] = {
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
    "claude-sonnet-5-6": (Decimal("2.00"), Decimal("10.00")),
    "claude-sonnet-5-5": (Decimal("2.00"), Decimal("10.00")),
    "claude-opus-5-6": (Decimal("4.00"), Decimal("20.00")),
    "claude-opus-5-5": (Decimal("4.00"), Decimal("20.00")),
}

MILLION = Decimal(1_000_000)


def compute_cost(model: str, tokens_in: int, tokens_out: int) -> Decimal | None:
    prices = PRICES_PER_MILLION.get(model)
    if prices is None:
        return None
    price_in, price_out = prices
    return (price_in * tokens_in + price_out * tokens_out) / MILLION
