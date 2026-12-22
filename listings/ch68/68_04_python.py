def mine_task(trace: RunTrace, fixtures: FixtureBuilder,
              redactor: TraceRedactor, labeller: LabelQueue) -> DraftTask | None:
    if trace.contains_restricted_data and not redactor.can_handle(trace):
        return None                              # never mine what cannot be cleaned
    mapping = redactor.consistent_mapping(trace)
    red_trace = redactor.apply(trace, mapping)
    fixture = fixtures.build(trace.touched_record_ids(), mapping)
    draft = DraftTask(
        input=red_trace.task_input,
        env_spec=EnvSpec(kind=trace.domain, fixture=fixture.uri),
        provenance=Provenance.mined(trace.trace_id, trace.outcome),
        tags=auto_tags(red_trace))
    labeller.enqueue(draft, context=red_trace)   # a person writes 'expected'
    return draft
