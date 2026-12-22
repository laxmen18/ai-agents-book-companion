def guard_test_edits(edits: list[AppliedEdit], task: CodeTask) -> list[Violation]:
    out = []
    for e in edits:
        if not is_test_file(e.path):
            continue
        if weakens_assertion(e.before, e.after):
            out.append(Violation.WEAKENED_ASSERTION(e.path))
        if removes_test(e.before, e.after) and not task.allows_test_removal:
            out.append(Violation.REMOVED_TEST(e.path))
    return out
