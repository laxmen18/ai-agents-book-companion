def bisect_own_history(self, test_cmd: str, good: str, bad: str) -> str:
    self.shell.run(f"git bisect start {bad} {good}")
    out = self.shell.run(f"git bisect run {test_cmd}", timeout=1800)
    sha = parse_first_bad(out)
    self.shell.run("git bisect reset")
    return sha
