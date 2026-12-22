    def call(self, name: str, **args) -> str:
        t0 = time.perf_counter()
        span = self.trace.record(
            step=self.step, kind="tool", name=f"{self.ns}.{name}",
            started_at=t0, duration_ms=0.0,
            attributes={"server": self.spec.name,
                        "server_version": self.server_info.get("version"),
                        "transport": self.spec.transport,
                        "request_bytes": len(json.dumps(args))})
        try:
            text, is_error = self._call_inner(name, args)
        finally:
            span.duration_ms = (time.perf_counter() - t0) * 1000
        span.attributes |= {"response_bytes": len(text),
                            "tool_error": is_error}     # NOT span.error
        return text
