        case (S.AWAITING_MODEL, "delegate"):
            rs.child = ctx.spawn(event.subtask,
                                 budget=ctx.budget.split(event.share))
            return _to(rs, S.DELEGATING)

        case (S.DELEGATING, "child_terminal"):
            rs.messages.append(ctx.summarise_child(event.child_state))
            return _to(rs, S.AWAITING_MODEL)
