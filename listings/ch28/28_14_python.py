PERSONAL = re.compile(r"\b(my|mine|our|i|we|remember|usual|always|prefer|last time)\b",
                      re.I)

def should_recall(turn: str, rs: RunState, last_call_failed: bool) -> bool:
    if rs.step == 1:
        return True                       # the task itself, always
    if PERSONAL.search(turn):
        return True
    if last_call_failed and rs.repeats == 0:
        return True                       # "have I hit this before" (28.1)
    return False
