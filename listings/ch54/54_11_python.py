@dataclass
class ChangeSet:
    """An ordered set of independently deployable changes."""
    phases: list[Phase]

@dataclass
class Phase:
    name: str
    repos: dict[str, Diff]            # repo -> its part of this phase
    deployable_alone: bool            # must be True for every phase
    depends_on: list[str]             # earlier phase names
    verify: str                       # how to check before proceeding
