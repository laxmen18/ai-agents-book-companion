@dataclass
class Entry:
    key: str
    value: Any
    schema: str                     # the typed shape, section 57.1.4
    written_by: str
    at_step: int
    supersedes: str | None
    confidence: float

class Blackboard:
    """Append-only. Nothing is mutated; a correction supersedes."""

    def __init__(self):
        self.log: list[Entry] = []
        self.step = 0                          # advanced by the runtime each round
        self._current: dict[str, str] = {}     # key -> id of the entry that stands

    def write(self, agent: str, key: str, value, *, schema: str,
              supersedes: str | None = None, confidence: float = 1.0) -> str:
        if supersedes and not self._is_current(supersedes):
            raise StaleWrite(supersedes)       # someone else corrected it first
        entry = Entry(key, value, schema, agent, self.step, supersedes, confidence)
        self.log.append(entry)
        self._current[key] = entry.id
        self._notify(key, entry)               # wakes agents watching this key
        return entry.id

    def read(self, key: str) -> Entry | None: ...
    def history(self, key: str) -> list[Entry]: ...
    def watch(self, pattern: str, agent: str) -> None: ...
    async def wait_for_change(self, pattern: str, timeout_s: float) -> Entry | None: ...
