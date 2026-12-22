def definitions(self, dynamic: set[str] = frozenset()) -> list[dict]:
    stable = sorted(t for t in self._tools if t not in dynamic)
    added  = sorted(dynamic)
    return [self._render(n) for n in stable + added]
