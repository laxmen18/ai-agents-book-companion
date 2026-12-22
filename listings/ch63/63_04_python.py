def escalation_paths(g: AuthGraph, start: Principal,
                     max_len: int = 4) -> list[Path]:
    # Every path from `start` to a capability `start` does not hold
    # directly. Each is either intended or a finding.
    direct = g.capabilities_of(start)
    found = []
    for path in g.simple_paths_from(start, max_len=max_len):
        end = path[-1]
        if end.kind is NodeKind.CAPABILITY and end not in direct:
            found.append(Path(nodes=path, reason=classify(path)))
    return found

def classify(path: list[Node]) -> str:
    kinds = [n.kind for n in path]
    if NodeKind.STORE in kinds and kinds.index(NodeKind.STORE) < len(kinds) - 2:
        return "write-then-read"                  # section 63.2, path 3
    if any(n.is_service_identity for n in path):
        return "confused deputy"                  # path 1
    return "chaining"                             # path 2
