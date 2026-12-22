def compact(msgs: list[Message], pinned: PinnedFacts, cfg) -> tuple[list[Message], PinnedFacts]:
    head = msgs[:2]                           # system + task, verbatim
    tail = msgs[-cfg.keep_recent_messages:]   # invariant 4
    middle = msgs[2:-cfg.keep_recent_messages]
    if len(middle) < cfg.min_to_compact:
        return msgs, pinned

    # 1. Extract before summarising. Order matters: the summariser is
    #    allowed to lose anything the extractor already captured.
    pinned = pinned.merge(extract_pinned(middle))

    # 2. Summarise the middle, telling the model what it may drop.
    summary = ask(COMPACT_PROMPT, render(middle),
                  temperature=0.0).message.content

    # 3. Reassemble. The pinned block sits AFTER the summary and before
    #    the tail, so the exact facts are the last thing before recency.
    block = Message(role="user", content=(
        "[Earlier steps, compacted]\n" + summary +
        "\n\n[Exact facts carried forward, do not paraphrase these]\n" +
        pinned.render()))

    out = head + [block] + tail
    assert_invariants(out, original_task=head[1].content)    # section 27.2
    return out, pinned
