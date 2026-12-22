            for call in completion.message.tool_calls:
                fp = call_fingerprint(call)                              # +
                if fp in seen_calls:                                     # +
                    observation = (                                      # +
                        f"REPEAT: you already called {call.name} with "  # +
                        f"these exact arguments at step {seen_calls[fp]} "  # +
                        f"and got the result above. Try something "      # +
                        f"different, or stop and report what you found.")  # +
                    repeats += 1                                         # +
                    if repeats >= 3:                                     # +
                        return Result(answer=None, steps=step,           # +
                                      stopped_because="loop", ...)       # +
                else:                                                    # +
                    seen_calls[fp] = step                                # +
                    observation = self.registry.execute(call)
