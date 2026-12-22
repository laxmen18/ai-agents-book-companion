@dataclass(frozen=True)
class CallRecord:
    kind: Literal["model", "tool"]
    key: str               # hash of the canonical request
    request: dict          # stored for divergence diagnosis
    response: dict
    latency_ms: int
    usage: dict | None

class RecordingModel:
    def __init__(self, inner: Model, sink: list[CallRecord]):
        self.inner, self.sink = inner, sink

    def complete(self, request: ModelRequest) -> ModelResponse:
        t0 = time.monotonic()
        resp = self.inner.complete(request)
        self.sink.append(CallRecord(
            "model", request_key(request), request.to_dict(), resp.to_dict(),
            int((time.monotonic() - t0) * 1000), resp.usage.to_dict()))
        return resp
