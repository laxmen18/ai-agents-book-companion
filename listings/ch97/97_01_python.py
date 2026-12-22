@dataclass(frozen=True)
class ModelEntry:
    id: str                       # platform name: "provider_a/large"
    provider: str
    provider_model: str           # the pinned provider identifier, with snapshot date
    context_window: int
    max_output: int
    supports: frozenset[str]      # {"tools", "parallel_tools", "json_schema",
                                  #  "reasoning", "vision", "streaming"}
    cache: Literal["automatic", "explicit", "none"]
    cache_min_prefix: int         # tokens below which no caching happens
    price: PriceRef               # versioned price table entry (§97.6)
    deprecated_after: date | None # §76.6: known retirement date
    family: str                   # for prompt-compatibility and fallback rules
