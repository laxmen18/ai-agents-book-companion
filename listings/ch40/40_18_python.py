for tick in range(max_ticks):
    if reason := store.cancel_requested(rid):               # section 41.4
        return cancel_graph(deps, executor, state, lease, g, gs, before, reason,
                            blobs=blobs, index=index)
    starting = executor.advance(g, gs)
    events = carried + executor.events + [("node_started", {"node": n.id})
                                          for n in starting]
    carried = []
    status, resume, note = status_after(g, gs, starting)
    checkpoint_hook("before_graph_commit", tick)
    state, before = gstore.commit(state, lease, events, g, gs, before, status=status,
                                  resume=resume, note=note, blobs=blobs, index=index)
    checkpoint_hook("after_graph_commit_before_start", tick)
    executor.start(starting, g, gs)
    checkpoint_hook("after_start", tick)

    if status is RunStatus.SUSPENDED and resume.kind == "children":
        # A child may have finished between our harvest and our commit;
        # its wake found us still RUNNING and did nothing. Look once.
        if any(deps.runtime.get(c).terminal for c in gs.children.values()):
            store.fire(children_key(rid))
    if status is not RunStatus.RUNNING:
        break
    deps.pool.wait(timeout=deps.lease_ttl_s / 3)
    lease = store.renew(lease, ttl_s=deps.lease_ttl_s)
