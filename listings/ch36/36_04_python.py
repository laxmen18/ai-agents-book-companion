DETERMINISTIC_CUES = [
    (re.compile(r"\b\d[\d,]*\s*[-+*/x]\s*\d"), "arithmetic"),
    (re.compile(r"\b(sort|rank|order)\b.*\b(by|descending|ascending)\b"), "sorting"),
    (re.compile(r"\b(how many|count|total number)\b"), "counting"),
    (re.compile(r"\b(days|weeks|months) (between|from|after|before)\b"), "dates"),
    (re.compile(r"\b(percent|percentage|median|average|mean|std)\b"), "stats"),
    (re.compile(r"\b(intersection|union|difference|overlap) of\b"), "sets"),
]

def route_subproblem(text: str) -> str | None:
    """Returns the kind of deterministic subproblem present, if any. A hit
    means: do not let the model compute this; give it the interpreter."""
    for pattern, kind in DETERMINISTIC_CUES:
        if pattern.search(text):
            return kind
    return None
