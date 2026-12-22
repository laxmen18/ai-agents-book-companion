@dataclass(frozen=True)
class Attribution:
    tenant: str
    user: str | None
    feature: str             # "support.refund", "code.review", ...
    run_id: str
    config_id: str
    origin: str              # "interactive" | "scheduled" | "eval" | "background"

_attr: ContextVar[Attribution] = ContextVar("attribution")

def record_usage(call_kind: str, usage: Usage, price: Prices) -> None:
    a = _attr.get()          # raises if missing: untagged spend is a bug
    USAGE.write(**asdict(a), kind=call_kind,
                input=usage.input, cached=usage.cached, output=usage.output,
                reasoning=usage.reasoning, tool_cost=usage.tool_cost,
                price_table=price.version, at=time.time())
