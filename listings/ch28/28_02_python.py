def record_episode(rs: RunState, result: Result, trace: Trace,
                   principal: str, store) -> str:
    """Called once, from the terminal transition of section 18.2.3."""
    ep = Episode(
        episode_id=new_id("ep"),
        principal=principal,
        task_summary=summarise_task(rs.messages[1].content),   # one sentence
        outcome={"answered": "succeeded", "failed": "failed"}
               .get(result.stopped_because, "abandoned"),
        failure_reason=(extract_failure(rs) if result.stopped_because != "answered"
                        else None),
        actions=[s.name for s in trace.spans if s.kind == "tool"],
        cost_usd=cost_of(trace), duration_s=int(time.time() - rs.started_at),
        trace_id=trace.run_id,                                 # a pointer, not a copy
        at=time.time())
    return store.episodes.put(ep, embedding=embed(ep.task_summary))
