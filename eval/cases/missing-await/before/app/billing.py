async def fetch_balance(client, account_id: str) -> int:
    response = await client.get(f"/accounts/{account_id}")
    return response.json()["balance"]
