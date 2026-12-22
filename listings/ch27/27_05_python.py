COMPACT_PROMPT = """You are compacting the middle of an agent's history so the
agent can continue working. You are not writing a report for a human.

Preserve, verbatim and in full:
  - every identifier (anything of the form prefix_alphanumeric)
  - every number the agent may need to reuse
  - every decision made, with one clause of rationale
  - every commitment made to the user
  - every error that is still unresolved
  - file paths, function names, line numbers

Compress freely:
  - repeated or superseded reasoning
  - tool output that has already been acted on
  - intermediate steps of a search that reached a conclusion

Write in the past tense, as a record of what happened. Do not speculate
about what should happen next; the agent will decide that.
If you are unsure whether something is still needed, keep it."""
