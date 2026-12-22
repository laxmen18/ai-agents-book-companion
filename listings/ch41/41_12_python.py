@dataclass
class Branch:
    """A concurrent branch gets a COPY-ON-WRITE view. Reads fall through
    to the parent; writes land in the overlay and are merged explicitly."""
    parent: Context
    overlay: dict[str, Any] = field(default_factory=dict)
    memory_writes: list[MemoryWrite] = field(default_factory=list)

    def get(self, k): return self.overlay.get(k, self.parent.get(k))
    def set(self, k, v): self.overlay[k] = v
