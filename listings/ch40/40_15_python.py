class GraphExecutor:
    def __init__(self, store, deps, cfg: GraphConfig):
        self.store, self.deps, self.cfg = store, deps, cfg

    def advance(self, run: RunState, g: TaskGraph, gs: GraphState) -> GraphState:
        """ONE tick. Called by the kernel (section 39.7), not a loop."""
        # 1. Harvest anything that finished since the last tick.
        for node_id, outcome in self.deps.pool.drain():
            gs.apply(node_id, outcome)
            if outcome.failed and g.nodes[node_id].attempts < g.nodes[node_id].max_attempts:
                gs.reset_to_ready(node_id)               # retry in place
            elif outcome.failed:
                gs.fail_descendants(node_id)             # section 40.1

        # 2. Loop guards BEFORE scheduling, so a runaway cycle cannot get
        #    another slot on the tick it exceeded its cap.
        for node_id in gs.cycle_heads(g):
            if reason := self.cfg.loop_guard.check(node_id, gs):
                gs.stop_cycle(node_id, reason)           # section 40.2

        # 3. Schedule what is ready, up to the run's own parallelism cap.
        ready = [n for n in g.ready(gs.done) if n.id not in gs.in_flight]
        ready.sort(key=lambda n: (-n.critical_path_slack_inverse,   # section 35.4
                                  n.est_duration_s))
        for node in ready[:self.free_slots(run, gs)]:
            gs.in_flight.add(node.id)
            self.deps.pool.submit(node, partial(self._run_node, node, gs))

        # 4. Deadlock check: nothing ready, nothing running, not finished.
        if not gs.in_flight and not ready and not gs.finished():
            gs.deadlock(g.blocked_reason(gs))
        return gs
