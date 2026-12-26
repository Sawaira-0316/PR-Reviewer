import asyncio


class Wallet:
    def __init__(self, balance: int):
        self.balance = balance

    async def withdraw(self, amount: int) -> bool:
        if self.balance >= amount:
            await asyncio.sleep(0)  # talk to the bank
            self.balance -= amount
            return True
        return False
