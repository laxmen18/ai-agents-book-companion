def step(rs: RunState, event: "Event", ctx) -> RunState:
    """Pure with respect to the world: every effect goes through ctx."""
    match (rs.state, event.kind):

        case (S.START, "start"):
            rs.started_at = event.at
            rs.messages = ctx.initial_messages(event.task)
            return _to(rs, S.AWAITING_MODEL)

        case (S.AWAITING_MODEL, "completion"):
            rs.step += 1
            rs.tokens_in += event.completion.input_tokens
            rs.messages.append(event.completion.message)
            calls = event.completion.message.tool_calls
            if not calls:                    # an answer on the last step counts
                rs.answer = event.completion.message.content
                return _to(rs, S.ANSWERED)
            over = ctx.budget.exceeded(steps=rs.step,
                                       input_tokens=rs.tokens_in,
                                       elapsed=event.at - rs.started_at)
            if over:
                return _to(rs, S.BUDGET_EXHAUSTED, note=over)
            rs.pending_calls = calls
            if any(ctx.needs_approval(c) for c in calls):
                rs.approval_id = ctx.request_approval(rs.run_id, calls)
                return _to(rs, S.AWAITING_APPROVAL)
            return _to(rs, S.EXECUTING_TOOLS)

        case (S.AWAITING_MODEL, "rate_limited"):
            rs.resume_at = event.at + event.retry_after
            return _to(rs, S.BACKING_OFF)

        case (S.BACKING_OFF, "timer"):
            rs.resume_at = None
            return _to(rs, S.AWAITING_MODEL)

        case (S.AWAITING_APPROVAL, "approved"):
            rs.approval_id = None
            return _to(rs, S.EXECUTING_TOOLS)

        case (S.AWAITING_APPROVAL, "denied"):
            rs.approval_id = None
            return _to(rs, S.FAILED, note="approval denied")

        case (S.EXECUTING_TOOLS, "tool_results"):
            rs.messages.extend(event.messages)
            rs.seen_calls.update(event.fingerprints)   # section 11.6.2
            rs.pending_calls = []
            if event.repeats_detected:
                rs.repeats += 1
                if rs.repeats >= 3:
                    return _to(rs, S.FAILED, note="loop")
            return _to(rs, S.AWAITING_MODEL)

    raise UnhandledTransition(rs.state, event.kind)
