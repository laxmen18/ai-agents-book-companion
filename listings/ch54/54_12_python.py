def check_scope(diff: Diff, task: CodeTask, journal: WorkJournal) -> ScopeVerdict:
    if diff.files_changed > task.expected_files * 3:
        return ScopeVerdict.escalate(
            f"{diff.files_changed} files changed; the task suggested "
            f"~{task.expected_files}. Confirm the scope before continuing.")
    unexplained = [f for f in diff.files if f not in journal.files_touched]
    if unexplained:
        return ScopeVerdict.warn(unexplained)    # touched without a recorded reason
    return ScopeVerdict.ok()
