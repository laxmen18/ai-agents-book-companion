@dataclass(frozen=True)
class Task:
    name: str
    prompt: str
    check: Callable[[str], bool]      # given the agent's answer, pass or fail
    tags: tuple[str, ...] = ()
