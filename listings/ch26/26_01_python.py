class Memory(Protocol):
    def recall(self, *, task: str, principal: str,
               budget_tokens: int) -> list[Recalled]:
        """What should be re-told, this turn, within this budget.

        The budget is not advisory. A memory layer that can return more
        than it was asked for is a memory layer that will, and section
        26.4.1 is the bill.
        """

    def observe(self, *, session: Session) -> None:
        """Called after a session. May write nothing, and usually
        should: section 29.1's precision target lives here."""
