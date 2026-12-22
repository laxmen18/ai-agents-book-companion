@dataclass
class Expectation:
    kind: Literal["appears", "disappears", "text_contains", "state_is",
                  "url_matches", "count_increases"]
    target: str | int | None        # an element name, id, or None for the page
    value: str | None = None

    def check(self, before: Observation, after: Observation) -> bool:
        match self.kind:
            case "appears":
                return (after.find_by_name(self.target) is not None
                        and before.find_by_name(self.target) is None)
            case "text_contains":
                node = after.find_by_name(self.target)
                return node is not None and self.value in node.text
            case "count_increases":
                return after.count(self.target) > before.count(self.target)
            case _:
                ...     # disappears, state_is, url_matches: in the repository
