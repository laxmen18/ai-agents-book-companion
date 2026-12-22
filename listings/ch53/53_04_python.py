class EditSession:
    """All edits within one attempt succeed together or leave no trace."""

    def __init__(self, repo: Repo, fs: Workspace, tools: RepoTools):
        self.repo, self.fs, self.tools = repo, fs, tools

    def __enter__(self) -> "EditSession":
        self.snapshot = self.repo.stash_ref()       # cheap: a git object
        self.applied: list[AppliedEdit] = []
        return self

    def apply(self, path: str, block: SearchReplace) -> ApplyResult:
        before = self.fs.read(path)
        result = apply_block(before, block.search, block.replace)
        if not result.ok:
            return result
        self.fs.write(path, result.text)
        self.applied.append(AppliedEdit(path, before, result.text))
        self.tools.invalidate(path)                 # section 52.8
        return result

    def rollback(self) -> None:
        for e in reversed(self.applied):
            self.fs.write(e.path, e.before)
            self.tools.invalidate(e.path)
        self.applied.clear()
