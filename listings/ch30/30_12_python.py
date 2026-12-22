class PrefixWatcher:
    """Hash the cacheable prefix each step. When it changes, say where."""
    def __init__(self):
        self.prev: str | None = None
        self.prev_hash: str | None = None

    def check(self, prefix: str, step: int) -> str | None:
        h = hashlib.sha256(prefix.encode()).hexdigest()[:12]
        if self.prev_hash is not None and h != self.prev_hash:
            # The first differing line is almost always the whole story.
            a, b = self.prev.splitlines(), prefix.splitlines()
            i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y),
                     min(len(a), len(b)))
            msg = (f"step {step}: prefix changed at line {i}\n"
                   f"  was: {a[i][:120] if i < len(a) else '<end>'!r}\n"
                   f"  now: {b[i][:120] if i < len(b) else '<end>'!r}")
            self.prev, self.prev_hash = prefix, h
            return msg
        self.prev, self.prev_hash = prefix, h
        return None
