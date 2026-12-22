@dataclass(frozen=True)
class Handoff:
    ticket_id: str
    customer: CustomerSummary          # from the account system, not the agent
    reason: str                        # why it is escalated, from a fixed vocabulary
    customer_ask: str                  # the request, in the customer's words
    facts_established: list[Fact]      # with sources: order ids, dates, amounts
    actions_taken: list[EffectRecord]  # from the effect ledger (section 39)
    actions_proposed: list[ProposedAction]  # e.g. a refund awaiting a decision
    open_questions: list[str]
    draft_reply: str | None            # for the human to edit, never auto-sent
    transcript_ref: str                # full conversation, one click away
    sensitivity: list[str]             # e.g. "customer mentioned a bereavement"
