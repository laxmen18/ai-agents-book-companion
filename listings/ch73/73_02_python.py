class Cascade:
    def __init__(self, small: Model, large: Model, accept: Callable[[Response], bool]):
        self.small, self.large, self.accept = small, large, accept

    def complete(self, request: ModelRequest, trace) -> Response:
        r = self.small.complete(request)
        ok = self.accept(r)
        trace.event("cascade.first_tier", accepted=ok, model=self.small.name)
        if ok:
            return r
        return self.large.complete(request)       # same request; cache is per model
