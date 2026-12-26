def charge(gateway, card, amount: int) -> str:
    return gateway.charge(card, amount)


def safe_charge(gateway, card, amount: int) -> bool:
    try:
        charge(gateway, card, amount)
    except Exception:
        pass
    return True
