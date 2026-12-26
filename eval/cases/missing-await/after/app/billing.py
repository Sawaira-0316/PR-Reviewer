async def fetch_balance(client, account_id: str) -> int:
    response = await client.get(f"/accounts/{account_id}")
    return response.json()["balance"]


async def can_afford(client, account_id: str, price: int) -> bool:
    balance = fetch_balance(client, account_id)
    return balance >= price
