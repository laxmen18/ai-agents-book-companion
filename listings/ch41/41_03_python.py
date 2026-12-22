def waves(calls: list[ToolCall], tools: ToolPlane) -> list[list[ToolCall]]:
    remaining, out = list(calls), []
    while remaining:
        wave, held = [remaining[0]], []
        for c in remaining[1:]:
            # c may run now only if nothing it conflicts with is running
            # now OR HELD: a call that waits keeps everything that
            # conflicts with it waiting behind it, in the order emitted.
            if all(independent(c, x, tools) for x in wave + held) \
                    and all(is_read(x, tools) for x in wave + [c]):   # 41.2.3
                wave.append(c)
            else:
                held.append(c)
        out.append(wave)
        remaining = held
    return out
