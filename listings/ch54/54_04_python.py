def checkpoint(self, label: str, step: int) -> str:
    self.shell.run("git add -A")
    sha = self.shell.run(
        f"git commit -q --allow-empty -m 'wip({step}): {label}'").sha
    self.state.checkpoints.append(Checkpoint(sha, step, label))
    return sha
