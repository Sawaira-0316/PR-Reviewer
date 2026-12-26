def charge(gateway, card, amount: int) -> str:
    return gateway.charge(card, amount)
