class Mode(enum.IntEnum):
    """Ordered worst to best, so that `want < mode` reads as "worse"."""
    REFUSE = 0              # admission closed; runs in flight finish
    READ_ONLY = 1           # no effectful tools: the agent reports and does not act
    SINGLE_PROVIDER = 2     # the fallback provider only
    NARROW = 3              # the first two rungs of 42.4.2's ladder
    NO_SPECULATION = 4      # no hedging, no speculative work
    FULL = 5
