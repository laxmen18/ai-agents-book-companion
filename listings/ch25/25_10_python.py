    def call(self, name: str, **args) -> str:
        if not self.healthy():
            return tool_error(f"{self.ns}.{name} unavailable",
                              because=f"the {self.ns} server is not running",
                              now_what="continue without it, or report that "
                                       "this capability is unavailable")
        mid = next(self._ids)
        try:
            reply = self._rpc(
                {"jsonrpc": "2.0", "id": mid, "method": "tools/call",
                 "params": {"name": name, "arguments": args,
                            "_meta": self.meta}},     # version, capabilities
                timeout=self.spec.timeout)            # 5. the host's timeout
        except Timeout:
            self._cancel(mid)                         # best effort; see below
            raise                                     # section 24.1: AMBIGUOUS
        except (BrokenPipe, ProcessGone):
            self._schedule_restart()                  # 6. lifecycle
            return tool_error(f"{self.ns}.{name} failed",
                              because="the server process exited",
                              now_what="try a different approach")

        if "error" in reply:                          # PROTOCOL failure
            raise ProtocolError(reply["error"])       # not the model's problem
        result = reply["result"]
        if result.get("resultType", "complete") != "complete":
            raise ProtocolError("the server asked for input this host "
                                "never offered")       # 7. see below
        text = "\n".join(b["text"] for b in result.get("content", [])
                          if b.get("type") == "text")
        return text                                   # isError is already in it
