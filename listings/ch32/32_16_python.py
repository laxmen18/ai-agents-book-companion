DECOMPOSE_PROMPT = """Break this goal into subtasks.

GOAL: {goal}
THIS SITS UNDER: {ancestors}
ALREADY AVAILABLE (produced by other subtasks): {sibling_artifacts}
TOOLS: {available_tools}
STRATEGY: {strategy}

Rules:
  - Between 2 and 7 subtasks, or one per part when the split is over data.
    If you would write 1, the goal is already atomic: return 1 and set
    may_decompose false.
  - Every subtask must either name a tool or be further decomposable.
    If neither is true, do not include it.
  - Every subtask must produce something: a file, a value, a record, or a
    checkable change. A subtask that produces nothing is not a subtask.
  - Say how each one is checked. Prefer an assertion over an artifact, then
    a tool call, and only use a judgement call if neither is possible.
  - "after" names what must come first: an earlier subtask's goal, word for
    word, or an artifact that must exist.
  - Do not restate the goal. If your subtasks together just say the goal
    again, decompose differently or return 1 subtask.

Return JSON: {{"subtasks": [{{"goal", "may_decompose", "tool", "args",
"produces": [{{"name", "kind"}}], "consumes": ["artifact name"],
"after": ["..."], "done_when": {{"kind", "expr"}}, "est_steps"}}]}}"""
