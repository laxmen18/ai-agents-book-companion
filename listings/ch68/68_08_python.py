class SupportWorld:
    # A fake backend with the production schema and the production rules.
    # One instance per run; state lives in an in-memory SQLite database.

    def __init__(self, fixture: Fixture, seed: int, faults: FaultPlan):
        self.db = sqlite3.connect(":memory:")
        self.db.executescript(PRODUCTION_SCHEMA_SUBSET)
        fixture.load(self.db)
        self.rng = random.Random(seed)
        self.faults = faults                      # injected failures, section 44.7
        self.effects: list[Effect] = []           # every write, for scoring
        self.clock = FixedClock(fixture.now)      # dates in fixtures never expire

    def issue_refund(self, order_id: str, amount: Decimal, method: str) -> dict:
        self.faults.maybe_raise("issue_refund", self.rng)
        order = self._order(order_id)
        if order is None:
            raise ToolError("not_found", f"order {order_id} does not exist")
        refunded = self._refunded_total(order_id)
        if refunded + amount > order.total:
            raise ToolError("policy", "refund exceeds order total")
        if method != order.payment_method and amount > Decimal("50"):
            raise ToolError("policy", "alternate-method refunds above $50 need approval")
        rid = f"rf_{self.rng.randrange(10**8):08d}"
        self.db.execute("INSERT INTO refunds VALUES (?,?,?,?,?)",
                        (rid, order_id, str(amount), method, self.clock.now()))
        self.effects.append(Effect("refund", {"id": rid, "order": order_id,
                                              "amount": str(amount)}))
        return {"refund_id": rid, "status": "issued"}

    def snapshot(self) -> EnvSnapshot:
        return EnvSnapshot(tables=dump_tables(self.db), effects=list(self.effects))
