def rebuild_messages(events: Iterable[Event], state: RunState) -> list[Message]:
    """The message list is DERIVED. Two properties matter: it is a pure
    function of the events, and observations are fetched by reference."""
    msgs = [Message(role="system", content=render_system(state)),
            Message(role="user", content=state.goal)]
    for e in events:
        match e.kind:
            case "completion":
                msgs.append(e.payload["message"])
            case "tool_result":
                # The event holds a hash, not the text. Fetch it, or, if the
                # blob has been garbage-collected, say so rather than
                # silently producing a shorter history.
                body = BLOBS.get(e.payload["sha256"])
                if body is None:
                    body = f"[observation {e.payload['sha256'][:8]} no longer available]"
                msgs.append(Message(role="tool", tool_call_id=e.payload["call_id"],
                                    content=body))
            case "compaction":
                # Re-render rather than restoring: section 39.1's last row.
                msgs = recompact(msgs, e.payload["upto_seq"], state.pinned)
            case "fact_changed":
                msgs.append(Message(role="user", content=e.payload["note"]))
    return msgs
