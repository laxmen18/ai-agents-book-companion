class SharedStore:
    def __init__(self, ownership: dict[str, AgentId]):
        self.ownership = ownership                     # key -> the one agent that may write it

    def write(self, agent: AgentId, key: str, value, *, version: int) -> int:
        owner = self.ownership.get(key)
        if owner is not None and owner != agent:
            raise NotTheOwner(key, owner)              # rule 1, enforced
        cur = self._versions.get(key, 0)
        if version != cur:
            raise VersionConflict(key, expected=version, actual=cur)
        self._values[key], self._versions[key] = value, cur + 1
        self._audit.append(Write(agent, key, cur + 1, hash_of(value)))
        return cur + 1
