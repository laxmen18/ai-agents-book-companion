def apply_edit(self, path: str, patch: Patch) -> None:
    self.fs.apply(path, patch)
    self.outlines.invalidate(path)
    self.lsp.did_change(path, self.fs.read(path))    # synchronous notify
    self.map.mark_dirty()                            # rebuilt lazily
    # The semantic index is NOT updated: it is allowed to be stale, and
    # every result from it is checked against the live file before use.
