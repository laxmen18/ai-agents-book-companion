CORRECTION_CUE = re.compile(
    r"\b(actually|no,|not |instead|i meant|correction|i prefer|stop )", re.I)

def maybe_correction(turn: str, recalled: list[Recalled]) -> Correction | None:
    if not CORRECTION_CUE.search(turn) or not recalled:
        return None                      # 95%+ of turns exit here, free
    # Only now is a model call worth it, and only against what was recalled.
    return classify_correction(turn, recalled)
