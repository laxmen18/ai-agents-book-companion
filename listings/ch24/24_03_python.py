span = trace.record(step=step, kind="tool", name=call.name, ...,
                    attributes={"transport_attempts": n_attempts,
                                "total_wait_ms": waited_ms})
