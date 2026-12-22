RUBRIC = [
    Criterion(id="C1", text="Every numeric claim appears verbatim in the source",
              kind="grounding"),
    Criterion(id="C2", text="All four required sections are present and non-empty",
              kind="completeness"),
    Criterion(id="C3", text="The root cause is named with a file and line",
              kind="completeness"),
    Criterion(id="C4", text="No recommendation is made; this document reports only",
              kind="scope"),
]
