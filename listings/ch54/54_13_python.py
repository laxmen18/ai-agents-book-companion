COMPLETION_BLOCKERS = [
    (r"\bTODO\b|\bFIXME\b|\bXXX\b",        "marker added by this change"),
    (r"@(pytest\.mark\.)?skip",            "test skipped"),
    (r"raise NotImplementedError",         "unimplemented path"),
    (r"^\s*pass\s*$",                      "empty body (check manually)"),
    (r"return (True|None|0|\[\]|\{\})\s*#.*(stub|placeholder|for now)",
                                           "placeholder return"),
]

def gate_completion(diff: Diff, journal: WorkJournal) -> list[Blocker]:
    found = [Blocker(f, line, why)
             for f, line, why in scan_added_lines(diff, COMPLETION_BLOCKERS)]
    found += [Blocker(s.name, None, "planned step not marked done")
              for s in journal.plan if s.name not in journal.done]
    return found
