GENERATE = "..."        # whatever the task's normal system prompt is

CRITIQUE = """Check this draft against the task it was written for.
  1. Quote each explicit requirement; say satisfied or not.
  2. Is it in the requested format, with every required field?
  3. Does it contradict anything stated in the task?
Do not rewrite. Do not suggest stylistic improvements.
If all three pass, reply with exactly: NO ISSUES
Otherwise list the failures, one per line, each quoting the part of the
draft it refers to."""

REVISE = """Revise the draft to address each listed failure.
Change nothing that was not named in the critique."""
