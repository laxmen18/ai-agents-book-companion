@dataclass
class ApprovalRequest:
    headline: str               # "Refund $1,240.00 to C-5521 (Acme Ltd)"
    unusual: list[str]          # computed against baselines; may be empty
    evidence: list[EvidenceRef] # from the source system, not the agent
    origin: str                 # the ticket or request that started this
    action_label: str           # "Approve refund"
    expires_at: datetime        # section 65.5
    run_id: str
    call_hash: str              # section 65.6: what was approved, exactly

def unusual_flags(call: ToolCall, baselines: Baselines) -> list[str]:
    flags = []
    amt = call.arguments.get("amount")
    typical = baselines.median_amount(call.name, call.arguments.get("customer_id"))
    if amt and typical and amt > 3 * typical:
        flags.append(f"{amt / typical:.0f}x this customer's typical amount")
    if recipients := call.arguments.get("recipients"):
        external = [r for r in recipients if not baselines.is_internal(r)]
        if external:
            flags.append(f"{len(external)} external recipients")
    return flags
