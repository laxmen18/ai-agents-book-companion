def check_base_drift(self) -> Drift:
    self.shell.run("git fetch -q origin")
    base = self.state.base_sha
    head = self.shell.run(f"git rev-parse origin/{self.state.base_branch}").out
    if base == head:
        return Drift.none()
    changed = set(self.shell.run(f"git diff --name-only {base}..{head}").lines)
    overlap = changed & set(self.state.files_touched)
    return Drift(commits_behind=count_between(base, head),
                 overlapping_files=overlap)
