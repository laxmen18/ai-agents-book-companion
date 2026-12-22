def write_memory(entry: MemoryEntry, kind: Kind, deps) -> WriteResult:
    worst = min((s.trust for s in entry.derived_from), default=Trust.HIGH)
    if kind in (Kind.PREFERENCE, Kind.INSTRUCTION) and worst < Trust.SEMI:
        return WriteResult.refused("preferences and instructions may only be "
                                   "derived from the user or the operator")
    if worst < Trust.SEMI:
        entry, kind = as_observation(entry), Kind.OBSERVATION   # "S said X", not "X"
    return deps.memory.put(entry, kind=kind)
