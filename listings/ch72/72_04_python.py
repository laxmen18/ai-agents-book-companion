class RunBudget:
    def __init__(self, cap_usd: float):
        self.cap, self.spent, self.reserved = cap_usd, 0.0, 0.0
        self.lock = asyncio.Lock()

    async def reserve(self, estimate: float) -> Reservation:
        async with self.lock:
            if self.spent + self.reserved + estimate > self.cap:
                raise BudgetExhausted(remaining=self.cap - self.spent - self.reserved)
            self.reserved += estimate
            return Reservation(self, estimate)

    async def settle(self, r: Reservation, actual: float) -> None:
        async with self.lock:
            self.reserved -= r.estimate
            self.spent += actual
