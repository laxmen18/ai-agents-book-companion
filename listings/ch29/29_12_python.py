@dataclass
class MemoryTask:
    setup: list[str]          # earlier sessions, run first, memory written
    prompt: str               # the task, in a NEW session
    check: Callable[[str], bool]
    requires: str             # which memory it needs; for diagnosis
