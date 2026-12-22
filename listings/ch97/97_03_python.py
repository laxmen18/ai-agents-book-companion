@dataclass(frozen=True)
class UsageRecord:
    at: datetime
    tenant: str
    product: str
    run_id: str
    step: int
    principal: str
    route_hint: str | None
    model_id: str                 # platform name
    served_by: str                # pinned provider model
    fallback_depth: int
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_tokens: int         # §8.4.3: billed even when not shown
    price_version: str            # which price table priced this record
    cost_usd: Decimal             # computed at write time, never recomputed
    latency_ms: int
    ttft_ms: int | None           # time to first token, for streamed calls
    outcome: str                  # ok, or the error class of §97.2.2
    attempt: int
