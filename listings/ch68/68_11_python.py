class ReplayModel:
    def __init__(self, records: list[CallRecord], mode: str = "strict"):
        self.by_key = {r.key: r for r in records if r.kind == "model"}
        self.in_order = [r for r in records if r.kind == "model"]
        self.i, self.mode = 0, mode
        self.divergences: list[Divergence] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        key = request_key(request)
        rec = self.by_key.get(key)
        if rec is None:
            expected = self.in_order[self.i] if self.i < len(self.in_order) else None
            self.divergences.append(Divergence(step=self.i, expected=expected,
                                               actual=request.to_dict()))
            if self.mode == "strict" or expected is None:
                raise ReplayDiverged(self.divergences[-1])
            rec = expected                     # 'sequential': serve the next recorded response
        self.i += 1
        return ModelResponse.from_dict(rec.response)
