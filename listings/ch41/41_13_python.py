def merge(branches: list[Branch], parent: Context,
          resolve: Callable[[str, list[Any]], Any]) -> None:
    keys = {k for b in branches for k in b.overlay}
    for k in sorted(keys):                  # the context ends up in a prompt: fixed order
        vals = [b.overlay[k] for b in branches if k in b.overlay]
        parent.set(k, vals[0] if len(vals) == 1 else resolve(k, vals))
    for b in branches:                      # only the survivors were passed in
        parent.memory.extend(b.memory_writes)
