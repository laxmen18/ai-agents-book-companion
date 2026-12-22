class GraphExecutor:
    def __init__(self, deps, cfg: GraphConfig):
        self.deps, self.cfg = deps, cfg
        self.events: list[tuple[str, dict]] = []    # what this tick did, for the log

    def advance(self, g: TaskGraph, gs: GraphState) -> list[Node]:
        """ONE tick, called once per transition by the worker loop of
        section 40.6. Returns the nodes to start, and the caller starts
        them AFTER it has committed this tick: in flight is an intent
        (section 39.3.1)."""
        self.events = []
        # 1. Harvest anything that finished since the last tick.
        for node_id, outcome in self.harvest(g, gs):
            gs.apply(node_id, outcome)
            self.record(g, gs, node_id, outcome)
            if outcome.failed and gs.attempts[node_id] < g.nodes[node_id].max_attempts:
                gs.reset_to_ready(node_id)               # retry in place
            elif outcome.failed:
                gs.skip_dependents(g, node_id)           # section 40.1
            elif outcome.mutation:
                self.mutate(g, gs, outcome.mutation)     # section 40.3

        # 2. Boundaries BEFORE scheduling. A compound whose leaves are all
        #    done has its own criterion checked, and a loop is turned, before
        #    anything downstream can see it as finished; a runaway cycle
        #    cannot get another slot past its cap.
        for nid in sorted((n.id for n in g.compounds()), key=g.depth, reverse=True):
            if not self.pass_complete(g, gs, nid):                   # inner first
                continue
            verdict = (turn_loop(g, gs, nid, self.deps) if nid in g.loops   # 40.2
                       else close_compound(g, gs, nid, self.deps))          # 32.1
            self.note("boundary", node=nid, verdict=verdict)
            if verdict not in ("exit", "again"):
                self.stop(g, gs, nid, verdict)

        # 3. Schedule what is ready, up to the run's own parallelism cap.
        held = gs.in_flight | gs.failed | gs.skipped | gs.needs_human.keys()
        ready = [n for n in g.ready(gs.done) if n.id not in held]
        tail = longest_tail(g)                                       # section 35.4
        ready.sort(key=lambda n: (-tail[n.id], n.est_steps))
        starting = []
        for node in self.admit(ready, g, gs):
            if node.tool == SUBAGENT:
                gs.children[node.id] = child_run_id(node, gs)        # section 40.5
            else:
                key = gs.keys[node.id] = content_key(node, gs, self.deps)
                if cached := reusable(node, key, self.deps):
                    gs.apply(node.id, cached)                        # section 40.6.1
                    self.record(g, gs, node.id, cached)
                    continue
                if earlier := self.repeats(node, key, gs):           # an effect, and
                    gs.mark_needs_human(node.id, earlier)            # done before: ask
                    continue
            gs.in_flight.add(node.id)
            starting.append(node)

        # 4. Deadlock check: nothing ready, nothing running, not finished.
        if not gs.in_flight and not ready and not gs.finished(g):
            gs.stopped = gs.blocked_reason(g)
        return starting
