class SessionMemory:
    """Corrections take effect immediately, in this session, before any
    store write has happened."""
    def __init__(self, store, principal: str):
        self.store, self.principal = store, principal
        self.overlay: dict[str, Correction] = {}     # keyed by subject+kind

    def note_correction(self, subject: str, kind: str, text: str) -> None:
        self.overlay[f"{subject}|{kind}"] = Correction(
            text=text, at=time.time(), source="user_stated")

    def recall(self, *, task: str, budget_tokens: int) -> list[Recalled]:
        out = self.store.recall(task=task, principal=self.principal,
                                budget_tokens=budget_tokens)
        # Overlay wins, and the superseded value is not shown at all: the
        # user does not want to see the thing they just corrected.
        out = [m for m in out if f"{m.subject}|{m.kind}" not in self.overlay]
        return list(self.overlay.values()) + out
