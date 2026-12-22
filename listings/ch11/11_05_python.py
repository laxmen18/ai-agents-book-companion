    def run(self, task: str) -> Result:
        trace = Trace()                                          # +
        messages = [...]

        for step in range(1, self.max_steps + 1):
            t0 = time.perf_counter()                             # +
            completion = complete(...)
            trace.record(step=step, kind="model", name=self.model,   # +
                         started_at=t0,                              # +
                         duration_ms=(time.perf_counter() - t0) * 1000,  # +
                         input_tokens=completion.input_tokens,        # +
                         output_tokens=completion.output_tokens,      # +
                         attributes={"stop_reason": completion.stop_reason,  # +
                                     "n_tool_calls":                          # +
                                         len(completion.message.tool_calls)}) # +
            ...
            for call in completion.message.tool_calls:
                t1 = time.perf_counter()                         # +
                observation = self.registry.execute(call)
                trace.record(step=step, kind="tool", name=call.name,  # +
                             started_at=t1,                           # +
                             duration_ms=(time.perf_counter() - t1) * 1000,  # +
                             error=observation[:200]                          # +
                                   if observation.startswith("ERROR") else None, # +
                             attributes={"arguments": call.arguments,          # +
                                         "observation_chars": len(observation)}) # +
