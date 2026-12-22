@dataclass(frozen=True)
class GraphMutation:
    kind: Literal["add_subtree", "replace_subtree"]
    nodes: tuple[Node, ...]
    root: str | None = None             # replace_subtree: the node whose subtree goes
