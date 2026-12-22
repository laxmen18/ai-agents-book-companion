def execute_dag(g: TaskGraph, run_id: str, deps, max_parallel: int = 4) -> GraphState:
    gs = GraphState(run_id)
    with WorkerPool(max_parallel) as pool:
        while not gs.finished(g):
            ready = [n for n in g.ready(gs.done)          # section 32.3
                     if n.id not in gs.in_flight | gs.failed]
            if not ready and not gs.in_flight:
                raise Deadlocked(gs.blocked_reason(g))    # section 40.1
            for node in ready[:pool.free_slots()]:
                gs.in_flight.add(node.id)
                pool.submit(node, partial(run_node, node, gs, deps))
            pool.wait()
            for node_id, outcome in pool.drain():
                gs.apply(node_id, outcome)
    return gs
